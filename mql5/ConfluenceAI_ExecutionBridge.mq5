//+------------------------------------------------------------------+
//|                               ConfluenceAI_ExecutionBridge.mq5   |
//|                      CONFLUENCE AI V1.8 — Demo Execution Bridge  |
//|                                          Apache-2.0 Open Source  |
//+------------------------------------------------------------------+
//| NON-NEGOTIABLE SAFETY INVARIANTS ENFORCED INSIDE MT5 TERMINAL:   |
//| 1. DEMO-ONLY: Rejects every broker mutation unless               |
//|    AccountInfoInteger(ACCOUNT_TRADE_MODE)==ACCOUNT_TRADE_MODE_DEMO|
//| 2. ZERO DLL IMPORTS: Uses native MQL5 File IO and CryptEncode    |
//|    (SHA-256 HMAC) inside MQL5/Files/ConfluenceAI/.               |
//| 3. ACCOUNT-BOUND: Revalidates account fingerprint and trade mode |
//|    immediately before every OrderSend / PositionModify / Close.  |
//| 4. MANDATORY PROTECTIVE STOP: Refuses market entries without SL. |
//| 5. DUPLICATE & EXPIRY GUARD: Rejects replayed or expired IDs.    |
//| 6. HUMAN INTERVENTION: Emits OnTradeTransaction events so        |
//|    CONFLUENCE AI detects manual closes/SL/TP edits immediately.  |
//+------------------------------------------------------------------+
#property copyright "CONFLUENCE AI — Ivan Lee Dorillo"
#property link      "https://github.com/ivanleedorillo-ops/CONFLUENCE-AI"
#property version   "1.80"
#property strict

#include <Trade\Trade.mqh>

//--- Operator-configured inputs (no passwords, no network sockets, no DLLs)
input string   InpBridgeSubdir       = "ConfluenceAI"; // Subfolder inside MQL5/Files
input string   InpAuthorizedSymbol   = "XAUUSD";       // Single authorized symbol for this chart
input long     InpStrategyMagic      = 180001;         // Dedicated CONFLUENCE AI magic number
input int      InpPollMilliseconds   = 500;            // Local file IPC polling interval
input int      InpHeartbeatSeconds   = 2;              // Heartbeat write cadence
input int      InpMaxDeviationPoints = 20;             // Default max slippage deviation in points
input bool     InpExecutionEnabled   = false;          // Safe default: DISABLED until operator enables

//--- Global state
CTrade   g_trade;
string   g_sharedSecret      = "";
string   g_terminalIdentity  = "";
string   g_accountFp         = "";
datetime g_lastHeartbeat     = 0;
bool     g_emergencyStop     = false;
string   g_processedIds[];
int      g_txSequence        = 0;

//+------------------------------------------------------------------+
//| Lowercase hex encoding helper                                    |
//+------------------------------------------------------------------+
string BytesToHexLower(const uchar &data[])
{
   string out = "";
   int n = ArraySize(data);
   for(int i = 0; i < n; i++)
      out += StringFormat("%02x", data[i]);
   return out;
}

//+------------------------------------------------------------------+
//| Pure MQL5 SHA-256 hash using native CryptEncode (no DLLs)        |
//+------------------------------------------------------------------+
bool Sha256Bytes(const uchar &inputBytes[], uchar &digest[])
{
   uchar emptyKey[];
   ArrayResize(emptyKey, 0);
   ArrayResize(digest, 0);
   int res = CryptEncode(CRYPT_HASH_SHA256, inputBytes, emptyKey, digest);
   return (res > 0 && ArraySize(digest) == 32);
}

string Sha256Hex(const string text)
{
   uchar src[];
   int len = StringToCharArray(text, src, 0, WHOLE_ARRAY, CP_UTF8);
   if(len > 0 && src[len - 1] == 0)
      ArrayResize(src, len - 1);
   uchar digest[];
   if(!Sha256Bytes(src, digest))
      return "";
   return BytesToHexLower(digest);
}

//+------------------------------------------------------------------+
//| Pure MQL5 RFC 2104 HMAC-SHA256 (zero DLL dependencies)           |
//+------------------------------------------------------------------+
string HmacSha256Hex(const string keyStr, const string message)
{
   uchar keyBytes[];
   int klen = StringToCharArray(keyStr, keyBytes, 0, WHOLE_ARRAY, CP_UTF8);
   if(klen > 0 && keyBytes[klen - 1] == 0)
      ArrayResize(keyBytes, klen - 1);

   uchar blockKey[64];
   ArrayInitialize(blockKey, 0);
   if(ArraySize(keyBytes) > 64)
   {
      uchar hashedKey[];
      if(!Sha256Bytes(keyBytes, hashedKey))
         return "";
      for(int i = 0; i < 32; i++)
         blockKey[i] = hashedKey[i];
   }
   else
   {
      for(int i = 0; i < ArraySize(keyBytes); i++)
         blockKey[i] = keyBytes[i];
   }

   uchar msgBytes[];
   int mlen = StringToCharArray(message, msgBytes, 0, WHOLE_ARRAY, CP_UTF8);
   if(mlen > 0 && msgBytes[mlen - 1] == 0)
      ArrayResize(msgBytes, mlen - 1);

   uchar innerData[];
   ArrayResize(innerData, 64 + ArraySize(msgBytes));
   for(int i = 0; i < 64; i++)
      innerData[i] = (uchar)(blockKey[i] ^ 0x36);
   for(int i = 0; i < ArraySize(msgBytes); i++)
      innerData[64 + i] = msgBytes[i];

   uchar innerHash[];
   if(!Sha256Bytes(innerData, innerHash))
      return "";

   uchar outerData[];
   ArrayResize(outerData, 64 + 32);
   for(int i = 0; i < 64; i++)
      outerData[i] = (uchar)(blockKey[i] ^ 0x5c);
   for(int i = 0; i < 32; i++)
      outerData[64 + i] = innerHash[i];

   uchar finalHash[];
   if(!Sha256Bytes(outerData, finalHash))
      return "";

   return BytesToHexLower(finalHash);
}

//+------------------------------------------------------------------+
//| Helper utilities                                                 |
//+------------------------------------------------------------------+
string TradeModeString(const long mode)
{
   if(mode == ACCOUNT_TRADE_MODE_DEMO)    return "DEMO";
   if(mode == ACCOUNT_TRADE_MODE_CONTEST) return "CONTEST";
   if(mode == ACCOUNT_TRADE_MODE_REAL)    return "REAL";
   return "UNKNOWN";
}

string MarginModeString(const long mode)
{
   if(mode == ACCOUNT_MARGIN_MODE_RETAIL_NETTING) return "RETAIL_NETTING";
   if(mode == ACCOUNT_MARGIN_MODE_EXCHANGE)       return "EXCHANGE";
   if(mode == ACCOUNT_MARGIN_MODE_RETAIL_HEDGING) return "RETAIL_HEDGING";
   return "UNKNOWN";
}

string MaskLogin(const long login)
{
   string s = IntegerToString(login);
   int n = StringLen(s);
   if(n <= 2) return "****";
   if(n <= 4) return "**" + StringSubstr(s, n - 2);
   string stars = "";
   for(int i = 0; i < n - 4; i++) stars += "*";
   return stars + StringSubstr(s, n - 4);
}

string JsonEscape(const string s)
{
   string out = s;
   StringReplace(out, "\\", "\\\\");
   StringReplace(out, "\"", "\\\"");
   StringReplace(out, "\r", "");
   StringReplace(out, "\n", " ");
   return out;
}

string IsoUtcNow()
{
   MqlDateTime dt;
   TimeToStruct(TimeGMT(), dt);
   return StringFormat("%04d-%02d-%02dT%02d:%02d:%02d+00:00",
                       dt.year, dt.mon, dt.day, dt.hour, dt.min, dt.sec);
}

datetime ParseIsoUtc(const string iso)
{
   if(StringLen(iso) < 19)
      return 0;
   MqlDateTime dt;
   ZeroMemory(dt);
   dt.year = (int)StringToInteger(StringSubstr(iso, 0, 4));
   dt.mon  = (int)StringToInteger(StringSubstr(iso, 5, 2));
   dt.day  = (int)StringToInteger(StringSubstr(iso, 8, 2));
   dt.hour = (int)StringToInteger(StringSubstr(iso, 11, 2));
   dt.min  = (int)StringToInteger(StringSubstr(iso, 14, 2));
   dt.sec  = (int)StringToInteger(StringSubstr(iso, 17, 2));
   if(dt.year < 2020 || dt.mon < 1 || dt.mon > 12 || dt.day < 1 || dt.day > 31)
      return 0;
   return StructToTime(dt);
}

string ComputeCurrentAccountFingerprint()
{
   long login = AccountInfoInteger(ACCOUNT_LOGIN);
   string server = AccountInfoString(ACCOUNT_SERVER);
   string tradeMode = TradeModeString(AccountInfoInteger(ACCOUNT_TRADE_MODE));
   string termLower = g_terminalIdentity;
   StringToLower(termLower);
   string canonical = StringFormat(
      "{\"login\":\"%s\",\"server\":\"%s\",\"terminal_identity\":\"%s\",\"trade_mode\":\"%s\"}",
      IntegerToString(login),
      JsonEscape(server),
      JsonEscape(termLower),
      tradeMode
   );
   return Sha256Hex(canonical);
}

bool IsCommandProcessed(const string cmdId)
{
   int n = ArraySize(g_processedIds);
   for(int i = 0; i < n; i++)
      if(g_processedIds[i] == cmdId)
         return true;
   return false;
}

void MarkCommandProcessed(const string cmdId)
{
   int n = ArraySize(g_processedIds);
   if(n > 512)
   {
      for(int i = 0; i < n - 1; i++)
         g_processedIds[i] = g_processedIds[i + 1];
      g_processedIds[n - 1] = cmdId;
   }
   else
   {
      ArrayResize(g_processedIds, n + 1);
      g_processedIds[n] = cmdId;
   }
}

string ReadSmallFile(const string relPath)
{
   int handle = FileOpen(relPath, FILE_READ | FILE_TXT | FILE_ANSI | FILE_SHARE_READ | FILE_SHARE_WRITE);
   if(handle == INVALID_HANDLE)
      return "";
   string content = "";
   while(!FileIsEnding(handle))
   {
      if(StringLen(content) > 0) content += "\n";
      content += FileReadString(handle);
   }
   FileClose(handle);
   return content;
}

bool WriteTextFile(const string relPath, const string body)
{
   int handle = FileOpen(relPath, FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(handle == INVALID_HANDLE)
      return false;
   FileWriteString(handle, body);
   FileClose(handle);
   return true;
}

bool LoadBridgeSecret()
{
   string secretPath = InpBridgeSubdir + "\\bridge.key";
   string raw = ReadSmallFile(secretPath);
   StringTrimLeft(raw);
   StringTrimRight(raw);
   if(StringLen(raw) < 16)
      return false;
   g_sharedSecret = raw;
   return true;
}

bool CheckEmergencyStopFile()
{
   string flagPath = InpBridgeSubdir + "\\state\\emergency_stop.json";
   string raw = ReadSmallFile(flagPath);
   if(StringFind(raw, "\"emergency_stop_active\": true") >= 0 ||
      StringFind(raw, "\"emergency_stop_active\":true") >= 0)
   {
      g_emergencyStop = true;
   }
   return g_emergencyStop;
}

//+------------------------------------------------------------------+
//| Write ACK JSON to outbox/<command_id>.ack.json                   |
//+------------------------------------------------------------------+
void WriteAck(
   const string cmdId,
   const string intentId,
   const string status,
   const int retcode,
   const string message,
   const ulong orderTicket,
   const ulong dealTicket,
   const ulong posTicket,
   const double execPrice,
   const double execVol,
   const double reqVol,
   const double sl,
   const double tp
)
{
   string tradeMode = TradeModeString(AccountInfoInteger(ACCOUNT_TRADE_MODE));
   string fp = ComputeCurrentAccountFingerprint();
   string json = "{";
   json += "\"protocol_version\":\"confluence-mt5-bridge-v1\",";
   json += "\"command_id\":\"" + JsonEscape(cmdId) + "\",";
   json += "\"intent_id\":\"" + JsonEscape(intentId) + "\",";
   json += "\"status\":\"" + JsonEscape(status) + "\",";
   json += "\"broker_retcode\":" + IntegerToString(retcode) + ",";
   json += "\"broker_message\":\"" + JsonEscape(message) + "\",";
   json += "\"order_ticket\":" + (orderTicket > 0 ? IntegerToString((long)orderTicket) : "null") + ",";
   json += "\"deal_ticket\":" + (dealTicket > 0 ? IntegerToString((long)dealTicket) : "null") + ",";
   json += "\"position_ticket\":" + (posTicket > 0 ? IntegerToString((long)posTicket) : "null") + ",";
   json += "\"executed_price\":" + (execPrice > 0.0 ? DoubleToString(execPrice, _Digits) : "null") + ",";
   json += "\"executed_volume\":" + (execVol > 0.0 ? DoubleToString(execVol, 4) : "null") + ",";
   json += "\"requested_volume\":" + (reqVol > 0.0 ? DoubleToString(reqVol, 4) : "null") + ",";
   json += "\"stop_loss\":" + (sl > 0.0 ? DoubleToString(sl, _Digits) : "null") + ",";
   json += "\"take_profit\":" + (tp > 0.0 ? DoubleToString(tp, _Digits) : "null") + ",";
   json += "\"commission\":0.0,";
   json += "\"swap\":0.0,";
   json += "\"account_trade_mode\":\"" + tradeMode + "\",";
   json += "\"account_fingerprint\":\"" + fp + "\",";
   json += "\"received_at_utc\":\"" + IsoUtcNow() + "\",";
   json += "\"preflight_only\":false";
   json += "}";

   string path = InpBridgeSubdir + "\\outbox\\" + cmdId + ".ack.json";
   WriteTextFile(path, json);
}

//+------------------------------------------------------------------+
//| Publish state/heartbeat.json with account & open positions       |
//+------------------------------------------------------------------+
void WriteHeartbeat()
{
   long tradeMode = AccountInfoInteger(ACCOUNT_TRADE_MODE);
   long marginMode = AccountInfoInteger(ACCOUNT_MARGIN_MODE);
   long login = AccountInfoInteger(ACCOUNT_LOGIN);
   string server = AccountInfoString(ACCOUNT_SERVER);
   g_accountFp = ComputeCurrentAccountFingerprint();

   double bid = SymbolInfoDouble(InpAuthorizedSymbol, SYMBOL_BID);
   double ask = SymbolInfoDouble(InpAuthorizedSymbol, SYMBOL_ASK);
   long spreadPts = SymbolInfoInteger(InpAuthorizedSymbol, SYMBOL_SPREAD);

   string posJson = "[";
   int totalPos = PositionsTotal();
   bool first = true;
   for(int i = 0; i < totalPos; i++)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0 || !PositionSelectByTicket(ticket))
         continue;
      if(!first) posJson += ",";
      first = false;
      string pSym = PositionGetString(POSITION_SYMBOL);
      long pType = PositionGetInteger(POSITION_TYPE);
      long pMagic = PositionGetInteger(POSITION_MAGIC);
      double pVol = PositionGetDouble(POSITION_VOLUME);
      double pOpen = PositionGetDouble(POSITION_PRICE_OPEN);
      double pCurr = PositionGetDouble(POSITION_PRICE_CURRENT);
      double pSl = PositionGetDouble(POSITION_SL);
      double pTp = PositionGetDouble(POSITION_TP);
      double pProfit = PositionGetDouble(POSITION_PROFIT);
      double pSwap = PositionGetDouble(POSITION_SWAP);
      string pComment = PositionGetString(POSITION_COMMENT);
      posJson += "{";
      posJson += "\"position_ticket\":" + IntegerToString((long)ticket) + ",";
      posJson += "\"symbol\":\"" + JsonEscape(pSym) + "\",";
      posJson += "\"side\":\"" + (pType == POSITION_TYPE_BUY ? "BUY" : "SELL") + "\",";
      posJson += "\"magic_number\":" + IntegerToString(pMagic) + ",";
      posJson += "\"volume\":" + DoubleToString(pVol, 4) + ",";
      posJson += "\"entry_price\":" + DoubleToString(pOpen, _Digits) + ",";
      posJson += "\"current_price\":" + DoubleToString(pCurr, _Digits) + ",";
      posJson += "\"stop_loss\":" + DoubleToString(pSl, _Digits) + ",";
      posJson += "\"take_profit\":" + DoubleToString(pTp, _Digits) + ",";
      posJson += "\"floating_pnl\":" + DoubleToString(pProfit, 2) + ",";
      posJson += "\"swap\":" + DoubleToString(pSwap, 2) + ",";
      posJson += "\"comment\":\"" + JsonEscape(pComment) + "\"";
      posJson += "}";
   }
   posJson += "]";

   string json = "{";
   json += "\"protocol_version\":\"confluence-mt5-bridge-v1\",";
   json += "\"ea_name\":\"ConfluenceAI_ExecutionBridge\",";
   json += "\"ea_version\":\"1.8.0\",";
   json += "\"heartbeat_utc\":\"" + IsoUtcNow() + "\",";
   json += "\"terminal_connected\":" + (TerminalInfoInteger(TERMINAL_CONNECTED) ? "true" : "false") + ",";
   json += "\"trade_allowed\":" + (AccountInfoInteger(ACCOUNT_TRADE_ALLOWED) ? "true" : "false") + ",";
   json += "\"expert_trade_allowed\":" + ((TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) && MQLInfoInteger(MQL_TRADE_ALLOWED) && InpExecutionEnabled) ? "true" : "false") + ",";
   json += "\"account_trade_mode\":\"" + TradeModeString(tradeMode) + "\",";
   json += "\"account_margin_mode\":\"" + MarginModeString(marginMode) + "\",";
   json += "\"masked_login\":\"" + MaskLogin(login) + "\",";
   json += "\"account_fingerprint\":\"" + g_accountFp + "\",";
   json += "\"broker_server\":\"" + JsonEscape(server) + "\",";
   json += "\"terminal_identity\":\"" + JsonEscape(g_terminalIdentity) + "\",";
   json += "\"currency\":\"" + JsonEscape(AccountInfoString(ACCOUNT_CURRENCY)) + "\",";
   json += "\"balance\":" + DoubleToString(AccountInfoDouble(ACCOUNT_BALANCE), 2) + ",";
   json += "\"equity\":" + DoubleToString(AccountInfoDouble(ACCOUNT_EQUITY), 2) + ",";
   json += "\"floating_pnl\":" + DoubleToString(AccountInfoDouble(ACCOUNT_PROFIT), 2) + ",";
   json += "\"credit\":" + DoubleToString(AccountInfoDouble(ACCOUNT_CREDIT), 2) + ",";
   json += "\"margin_used\":" + DoubleToString(AccountInfoDouble(ACCOUNT_MARGIN), 2) + ",";
   json += "\"free_margin\":" + DoubleToString(AccountInfoDouble(ACCOUNT_MARGIN_FREE), 2) + ",";
   json += "\"margin_level\":" + DoubleToString(AccountInfoDouble(ACCOUNT_MARGIN_LEVEL), 2) + ",";
   json += "\"leverage\":" + IntegerToString(AccountInfoInteger(ACCOUNT_LEVERAGE)) + ",";
   json += "\"symbol\":\"" + JsonEscape(InpAuthorizedSymbol) + "\",";
   json += "\"bid\":" + DoubleToString(bid, _Digits) + ",";
   json += "\"ask\":" + DoubleToString(ask, _Digits) + ",";
   json += "\"spread_points\":" + IntegerToString(spreadPts) + ",";
   json += "\"open_positions\":" + posJson + ",";
   json += "\"pending_orders\":[],";
   json += "\"emergency_stop_active\":" + (g_emergencyStop ? "true" : "false");
   json += "}";

   WriteTextFile(InpBridgeSubdir + "\\state\\heartbeat.json", json);
   g_lastHeartbeat = TimeGMT();
}

//+------------------------------------------------------------------+
//| Parse key=value field from command text                          |
//+------------------------------------------------------------------+
string GetCmdField(const string body, const string key)
{
   string lines[];
   int count = StringSplit(body, '\n', lines);
   string prefix = key + "=";
   for(int i = 0; i < count; i++)
   {
      string line = lines[i];
      StringReplace(line, "\r", "");
      if(StringFind(line, prefix) == 0)
         return StringSubstr(line, StringLen(prefix));
   }
   return "";
}

//+------------------------------------------------------------------+
//| Execute one validated signed command file                        |
//+------------------------------------------------------------------+
void ProcessCommandFile(const string fileName)
{
   string relPath = InpBridgeSubdir + "\\inbox\\" + fileName;
   string body = ReadSmallFile(relPath);
   FileDelete(relPath); // Consume immediately to prevent duplicate replay

   string proto   = GetCmdField(body, "protocol_version");
   string cmdId   = GetCmdField(body, "command_id");
   string intent  = GetCmdField(body, "intent_id");
   string sessId  = GetCmdField(body, "session_id");
   string grantId = GetCmdField(body, "grant_id");
   string action  = GetCmdField(body, "action");
   string symbol  = GetCmdField(body, "symbol");
   string expMode = GetCmdField(body, "expected_trade_mode");
   string expFp   = GetCmdField(body, "expected_account_fingerprint");
   long   magic   = StringToInteger(GetCmdField(body, "magic_number"));
   double vol     = StringToDouble(GetCmdField(body, "volume"));
   double sl      = StringToDouble(GetCmdField(body, "stop_loss"));
   double tp      = StringToDouble(GetCmdField(body, "take_profit"));
   ulong  ticket  = (ulong)StringToInteger(GetCmdField(body, "position_ticket"));
   int    devPts  = (int)StringToInteger(GetCmdField(body, "max_deviation_points"));
   string comment = GetCmdField(body, "comment");
   string issued  = GetCmdField(body, "issued_at_utc");
   string expires = GetCmdField(body, "expires_at_utc");
   string sig     = GetCmdField(body, "hmac_sha256");

   if(cmdId == "")
      return;

   if(IsCommandProcessed(cmdId))
   {
      WriteAck(cmdId, intent, "duplicate_rejected", -1, "Duplicate command_id rejected", 0, 0, 0, 0, 0, vol, sl, tp);
      return;
   }
   MarkCommandProcessed(cmdId);

   // Emergency stop command always honored
   if(action == "emergency_stop")
   {
      g_emergencyStop = true;
      WriteAck(cmdId, intent, "emergency_acknowledged", 0, "Emergency stop activated in EA", 0, 0, 0, 0, 0, 0, 0, 0);
      WriteHeartbeat();
      return;
   }

   // Hard gate 1: HMAC-SHA256 verification
   string canonical =
      "protocol_version=" + proto +
      "|command_id=" + cmdId +
      "|intent_id=" + intent +
      "|session_id=" + sessId +
      "|grant_id=" + grantId +
      "|action=" + action +
      "|symbol=" + symbol +
      "|expected_trade_mode=" + expMode +
      "|expected_account_fingerprint=" + expFp +
      "|magic_number=" + IntegerToString(magic) +
      "|volume=" + DoubleToString(vol, 6) +
      "|stop_loss=" + DoubleToString(sl, 6) +
      "|take_profit=" + DoubleToString(tp, 6) +
      "|position_ticket=" + IntegerToString((long)ticket) +
      "|issued_at_utc=" + issued +
      "|expires_at_utc=" + expires;

   if(g_sharedSecret == "" || HmacSha256Hex(g_sharedSecret, canonical) != sig)
   {
      WriteAck(cmdId, intent, "auth_rejected", -2, "HMAC-SHA256 authentication failed", 0, 0, 0, 0, 0, vol, sl, tp);
      return;
   }

   // Hard gate 1b: Command expiration verification
   datetime expTime = ParseIsoUtc(expires);
   if(expTime == 0 || TimeGMT() >= expTime)
   {
      WriteAck(cmdId, intent, "expired_rejected", -14, "Command expired before execution", 0, 0, 0, 0, 0, vol, sl, tp);
      return;
   }

   // Hard gate 2: Authoritative DEMO account verification immediately before mutation
   long actualTradeMode = AccountInfoInteger(ACCOUNT_TRADE_MODE);
   if(actualTradeMode != ACCOUNT_TRADE_MODE_DEMO || expMode != "DEMO")
   {
      WriteAck(cmdId, intent, "account_mode_rejected", -3, "BLOCKED: Connected MT5 account is NOT DEMO", 0, 0, 0, 0, 0, vol, sl, tp);
      return;
   }

   string currentFp = ComputeCurrentAccountFingerprint();
   if(currentFp != expFp)
   {
      WriteAck(cmdId, intent, "account_mode_rejected", -4, "BLOCKED: Account fingerprint mismatch (account switched)", 0, 0, 0, 0, 0, vol, sl, tp);
      return;
   }

   if(!InpExecutionEnabled || g_emergencyStop || CheckEmergencyStopFile())
   {
      WriteAck(cmdId, intent, "rejected", -5, "Execution disabled or emergency stop active in EA", 0, 0, 0, 0, 0, vol, sl, tp);
      return;
   }

   if(symbol != InpAuthorizedSymbol || magic != InpStrategyMagic)
   {
      WriteAck(cmdId, intent, "rejected", -6, "Symbol or magic number does not match EA configuration", 0, 0, 0, 0, 0, vol, sl, tp);
      return;
   }

   g_trade.SetExpertMagicNumber(InpStrategyMagic);
   g_trade.SetDeviationInPoints(devPts > 0 ? devPts : InpMaxDeviationPoints);

   bool ok = false;
   if(action == "market_buy" || action == "market_sell")
   {
      if(vol <= 0.0 || sl <= 0.0)
      {
         WriteAck(cmdId, intent, "rejected", -7, "Market entry requires positive volume and mandatory protective stop-loss", 0, 0, 0, 0, 0, vol, sl, tp);
         return;
      }
      ok = (action == "market_buy")
           ? g_trade.Buy(vol, symbol, 0.0, sl, tp, comment)
           : g_trade.Sell(vol, symbol, 0.0, sl, tp, comment);
   }
   else if(action == "modify_sl" || action == "modify_tp")
   {
      if(ticket == 0 || !PositionSelectByTicket(ticket) || PositionGetInteger(POSITION_MAGIC) != InpStrategyMagic)
      {
         WriteAck(cmdId, intent, "rejected", -8, "Refused modifying non-existent or non-AI-owned position", 0, 0, ticket, 0, 0, vol, sl, tp);
         return;
      }
      double newSl = (action == "modify_sl") ? sl : PositionGetDouble(POSITION_SL);
      double newTp = (action == "modify_tp") ? tp : PositionGetDouble(POSITION_TP);
      if(newSl <= 0.0)
      {
         WriteAck(cmdId, intent, "rejected", -9, "Refused removing protective stop-loss", 0, 0, ticket, 0, 0, vol, sl, tp);
         return;
      }
      ok = g_trade.PositionModify(ticket, newSl, newTp);
   }
   else if(action == "close_position")
   {
      if(ticket == 0 || !PositionSelectByTicket(ticket) || PositionGetInteger(POSITION_MAGIC) != InpStrategyMagic)
      {
         WriteAck(cmdId, intent, "rejected", -10, "Refused closing non-existent or non-AI-owned position", 0, 0, ticket, 0, 0, vol, sl, tp);
         return;
      }
      ok = g_trade.PositionClose(ticket);
   }
   else if(action == "partial_close")
   {
      if(ticket == 0 || vol <= 0.0 || !PositionSelectByTicket(ticket) || PositionGetInteger(POSITION_MAGIC) != InpStrategyMagic)
      {
         WriteAck(cmdId, intent, "rejected", -11, "Refused invalid partial close", 0, 0, ticket, 0, 0, vol, sl, tp);
         return;
      }
      ok = g_trade.PositionClosePartial(ticket, vol);
   }
   else if(action == "cancel_pending")
   {
      if(ticket == 0 || !OrderSelect(ticket) || OrderGetInteger(ORDER_MAGIC) != InpStrategyMagic)
      {
         WriteAck(cmdId, intent, "rejected", -12, "Refused cancelling non-AI-owned pending order", ticket, 0, 0, 0, 0, vol, sl, tp);
         return;
      }
      ok = g_trade.OrderDelete(ticket);
   }
   else
   {
      WriteAck(cmdId, intent, "rejected", -13, "Unsupported action rejected explicitly", 0, 0, ticket, 0, 0, vol, sl, tp);
      return;
   }

   int ret = (int)g_trade.ResultRetcode();
   string status = "rejected";
   if(ok && (ret == TRADE_RETCODE_DONE || ret == TRADE_RETCODE_PLACED))
   {
      if(action == "modify_sl" || action == "modify_tp") status = "modified";
      else if(action == "close_position" || action == "partial_close") status = "closed";
      else if(action == "cancel_pending") status = "cancelled";
      else status = "filled";
   }
   else if(ok && ret == TRADE_RETCODE_DONE_PARTIAL)
   {
      status = "partial_fill";
   }

   WriteAck(
      cmdId,
      intent,
      status,
      ret,
      g_trade.ResultRetcodeDescription(),
      g_trade.ResultOrder(),
      g_trade.ResultDeal(),
      ticket > 0 ? ticket : g_trade.ResultOrder(),
      g_trade.ResultPrice(),
      g_trade.ResultVolume(),
      vol,
      sl,
      tp
   );
   WriteHeartbeat();
}

//+------------------------------------------------------------------+
//| Expert initialization                                            |
//+------------------------------------------------------------------+
int OnInit()
{
   g_terminalIdentity = TerminalInfoString(TERMINAL_DATA_PATH);
   LoadBridgeSecret();
   CheckEmergencyStopFile();
   EventSetMillisecondTimer(MathMax(250, InpPollMilliseconds));
   WriteHeartbeat();
   Print("CONFLUENCE AI V1.8 Bridge initialized. TradeMode=", TradeModeString(AccountInfoInteger(ACCOUNT_TRADE_MODE)),
         " ExecutionEnabled=", InpExecutionEnabled ? "true" : "false");
   return INIT_SUCCEEDED;
}

//+------------------------------------------------------------------+
//| Expert deinitialization                                          |
//+------------------------------------------------------------------+
void OnDeinit(const int reason)
{
   EventKillTimer();
}

//+------------------------------------------------------------------+
//| Poll local command inbox & publish periodic heartbeats           |
//+------------------------------------------------------------------+
void OnTimer()
{
   CheckEmergencyStopFile();
   if(g_sharedSecret == "")
      LoadBridgeSecret();

   string found = "";
   long search = FileFindFirst(InpBridgeSubdir + "\\inbox\\*.cmd", found);
   if(search != INVALID_HANDLE)
   {
      do
      {
         ProcessCommandFile(found);
      }
      while(FileFindNext(search, found));
      FileFindClose(search);
   }

   if(TimeGMT() - g_lastHeartbeat >= MathMax(1, InpHeartbeatSeconds))
      WriteHeartbeat();
}

//+------------------------------------------------------------------+
//| Capture broker trade transactions (including manual user edits!) |
//+------------------------------------------------------------------+
void OnTradeTransaction(
   const MqlTradeTransaction &trans,
   const MqlTradeRequest &request,
   const MqlTradeResult &result
)
{
   g_txSequence++;
   string json = "{";
   json += "\"protocol_version\":\"confluence-mt5-bridge-v1\",";
   json += "\"event_utc\":\"" + IsoUtcNow() + "\",";
   json += "\"tx_type\":" + IntegerToString((int)trans.type) + ",";
   json += "\"order_ticket\":" + IntegerToString((long)trans.order) + ",";
   json += "\"deal_ticket\":" + IntegerToString((long)trans.deal) + ",";
   json += "\"position_ticket\":" + IntegerToString((long)trans.position) + ",";
   json += "\"symbol\":\"" + JsonEscape(trans.symbol) + "\",";
   json += "\"price\":" + DoubleToString(trans.price, _Digits) + ",";
   json += "\"stop_loss\":" + DoubleToString(trans.price_sl, _Digits) + ",";
   json += "\"take_profit\":" + DoubleToString(trans.price_tp, _Digits) + ",";
   json += "\"volume\":" + DoubleToString(trans.volume, 4) + ",";
   json += "\"account_trade_mode\":\"" + TradeModeString(AccountInfoInteger(ACCOUNT_TRADE_MODE)) + "\",";
   json += "\"account_fingerprint\":\"" + ComputeCurrentAccountFingerprint() + "\"";
   json += "}";

   string fname = StringFormat("%s\\transactions\\tx_%I64d_%d.json", InpBridgeSubdir, (long)TimeGMT(), g_txSequence);
   WriteTextFile(fname, json);
   WriteHeartbeat();
}
//+------------------------------------------------------------------+
