//+------------------------------------------------------------------+
//|                               ConfluenceAI_ExecutionBridge.mq5   |
//|         CONFLUENCE AI V1.8.2 — Final Demo Readiness Bridge EA    |
//|                                          Apache-2.0 Open Source  |
//+------------------------------------------------------------------+
//| V1.8.2 EXECUTION-INTEGRITY INVARIANTS (ZERO DLL IMPORTS):        |
//| 1. SINGLE EXECUTING EA INSTANCE: Terminal-wide GlobalVariableTemp|
//|    mutex + state/ea_instance.lock with live ChartID verification.|
//|    Duplicate attachment returns INIT_FAILED immediately.         |
//| 2. STALE GRANT RESTART INVALIDATION: Mints fresh g_eaBootId on   |
//|    every OnInit(), deletes pre-restart state/active_grant.txt,   |
//|    and requires HMAC-verified ea_boot_id == g_eaBootId on grant. |
//| 3. PRE-DISPATCH GRANT CAPACITY RESERVATION: Durably records      |
//|    RESERVED before OrderSend in state/grant_reservations_*.log;  |
//|    accepted/submitted/uncertain orders keep capacity reserved.   |
//| 4. DURABLE IN-FLIGHT MARKER & FAIL-CLOSED STORAGE QUARANTINE:    |
//|    Retains state/inflight_intent.txt until outcome, reservation, |
//|    ownership, processed log, and ACK all persist cleanly; writes |
//|    state/uncertain_quarantine.json across restarts and fails     |
//|    closed (g_storageFailClosed) on ANY critical storage error.   |
//| 5. FIVE DISTINCT MT5 BROKER IDENTIFIERS: Emits order_ticket,     |
//|    deal_ticket, position_ticket (POSITION_TICKET),               |
//|    position_identifier (POSITION_IDENTIFIER), and                |
//|    deal_position_id (DEAL_POSITION_ID) independently everywhere. |
//| 6. NO g_inAiMutation BOOLEAN RELIANCE: Uses durable broker order |
//|    correlation (state/ea_ai_orders.log), DEAL_REASON evidence,   |
//|    and expected AI SL/TP/volume verification for async/OOO txns. |
//+------------------------------------------------------------------+
#property copyright "CONFLUENCE AI — Ivan Lee Dorillo"
#property link      "https://github.com/ivanleedorillo-ops/CONFLUENCE-AI"
#property version   "1.93"
#property strict

#include <Trade\Trade.mqh>

#define BRIDGE_PROTOCOL_VER "confluence-mt5-bridge-v1.9.2b"
#define BRIDGE_EA_VERSION   "1.9.2b"

//--- Operator-configured inputs (no passwords, no sockets, zero DLL imports)
input string   InpBridgeSubdir       = "ConfluenceAI"; // Subfolder inside MQL5/Files
input string   InpAuthorizedSymbol   = "XAUUSD";       // Exact single authorized symbol
input long     InpStrategyMagic      = 180001;         // Dedicated CONFLUENCE AI magic number
input int      InpPollMilliseconds   = 500;            // Local file IPC polling interval
input int      InpHeartbeatSeconds   = 2;              // Heartbeat write cadence
input int      InpMaxDeviationPoints = 20;             // Default max slippage deviation in points
input bool     InpExecutionEnabled   = false;          // Safe default: DISABLED until explicitly enabled

//--- Durable AI Position Ownership record inside EA (distinct ticket & identifier!)
struct EaOwnedPosition
{
   ulong  position_ticket;
   ulong  position_identifier;
   ulong  deal_position_id;
   string symbol;
   long   magic;
   string intent_id;
   string signal_id;
   double last_ai_vol;
   double last_ai_sl;
   double last_ai_tp;
   int    takeover_flag;
};

//--- Durable correlated AI order/deal ledger (replaces temporary g_inAiMutation flag!)
struct EaAiOrderRecord
{
   ulong  order_ticket;
   ulong  deal_ticket;
   ulong  position_ticket;
   ulong  position_identifier;
   string action;
   double exp_vol;
   double exp_sl;
   double exp_tp;
};

//--- Global state
CTrade           g_trade;
string           g_sharedSecret          = "";
string           g_terminalIdentity      = "";
string           g_accountFp             = "";
string           g_eaBootId              = "";
string           g_mutexVarName          = "";
bool             g_singleInstanceLocked  = false;
bool             g_storageFailClosed     = false;
string           g_storageFailReason     = "";
long             g_lastLogin             = -1;
string           g_lastServer            = "";
long             g_lastTradeMode         = -1;
datetime         g_lastHeartbeat         = 0;
long             g_heartbeatSeq          = 0;
string           g_activeSessionId       = "";
string           g_activeGrantId         = "";
bool             g_emergencyStop         = false;
bool             g_uncertainQuarantine   = false;
bool             g_bridgeSecretLoaded    = false;
bool             g_ipcHandshakeVerified  = false;
int              g_ipcLastErrorCode      = 0;
string           g_ipcLastHandshakeUtc   = "";
datetime         g_ipcLastErrLogTime     = 0;
int              g_ipcErrLogBurstCount   = 0;
int              g_txSequence            = 0;
string           g_processedCommandIds[];
string           g_processedIntentIds[];
string           g_consumedSignalIds[];
string           g_seenHandshakeIds[];
string           g_seenHandshakeNonces[];
EaOwnedPosition  g_ownedPositions[];
EaAiOrderRecord  g_aiOrderRecords[];

//--- Expected broker target during an active AI modify/partial-close (verified by target SL/TP/vol, NOT a blind boolean!)
bool             g_expectedMutActive     = false;
ulong            g_expectedMutPosId      = 0;
ulong            g_expectedMutPosTicket  = 0;
double           g_expectedMutSl         = 0.0;
double           g_expectedMutTp         = 0.0;
double           g_expectedMutVol        = 0.0;

//+------------------------------------------------------------------+
//| Pure MQL5 SHA-256 and RFC 2104 HMAC-SHA256 (zero DLL imports)    |
//+------------------------------------------------------------------+
string BytesToHexLower(const uchar &data[])
{
   string out = "";
   int n = ArraySize(data);
   for(int i = 0; i < n; i++)
      out += StringFormat("%02x", data[i]);
   return out;
}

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
//| String / Time / Mode Helpers                                     |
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

string DealReasonString(const long r)
{
   if(r == DEAL_REASON_CLIENT) return "CLIENT";
   if(r == DEAL_REASON_MOBILE) return "MOBILE";
   if(r == DEAL_REASON_WEB)    return "WEB";
   if(r == DEAL_REASON_EXPERT) return "EXPERT";
   if(r == DEAL_REASON_SL)     return "SL";
   if(r == DEAL_REASON_TP)     return "TP";
   if(r == DEAL_REASON_SO)     return "SO";
   return "UNKNOWN";
}

string DealEntryString(const long e)
{
   if(e == DEAL_ENTRY_IN)     return "IN";
   if(e == DEAL_ENTRY_OUT)    return "OUT";
   if(e == DEAL_ENTRY_INOUT)  return "INOUT";
   if(e == DEAL_ENTRY_OUT_BY) return "OUT_BY";
   return "UNKNOWN";
}

string OrderTypeString(const long t)
{
   if(t == ORDER_TYPE_BUY_LIMIT)       return "BUY_LIMIT";
   if(t == ORDER_TYPE_SELL_LIMIT)      return "SELL_LIMIT";
   if(t == ORDER_TYPE_BUY_STOP)        return "BUY_STOP";
   if(t == ORDER_TYPE_SELL_STOP)       return "SELL_STOP";
   if(t == ORDER_TYPE_BUY_STOP_LIMIT)  return "BUY_STOP_LIMIT";
   if(t == ORDER_TYPE_SELL_STOP_LIMIT) return "SELL_STOP_LIMIT";
   return "OTHER";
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

string IsoUtcFromEpoch(const datetime ts)
{
   if(ts <= 0) return "";
   MqlDateTime dt;
   TimeToStruct(ts, dt);
   return StringFormat("%04d-%02d-%02dT%02d:%02d:%02d+00:00",
                       dt.year, dt.mon, dt.day, dt.hour, dt.min, dt.sec);
}

string IsoUtcNow()
{
   return IsoUtcFromEpoch(TimeGMT());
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
   if(dt.year < 2020 || dt.mon < 1 || dt.mon > 12 || dt.day < 1 || dt.day > 31 ||
      dt.hour < 0 || dt.hour > 23 || dt.min < 0 || dt.min > 59 || dt.sec < 0 || dt.sec > 59)
      return 0;
   return StructToTime(dt);
}

bool ContainsForbiddenChars(const string s)
{
   return (StringFind(s, "|") >= 0 || StringFind(s, "\n") >= 0 || StringFind(s, "\r") >= 0);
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

//+------------------------------------------------------------------+
//| File I/O Helpers with Explicit Fail-Closed Error Propagation     |
//+------------------------------------------------------------------+
string ReadSmallFile(const string relPath, bool &fileOpened)
{
   fileOpened = false;
   ResetLastError();
   int handle = FileOpen(relPath, FILE_READ | FILE_TXT | FILE_ANSI | FILE_SHARE_READ | FILE_SHARE_WRITE);
   if(handle == INVALID_HANDLE)
      return "";
   fileOpened = true;
   string content = "";
   while(!FileIsEnding(handle))
   {
      if(StringLen(content) > 0) content += "\n";
      content += FileReadString(handle);
   }
   FileClose(handle);
   return content;
}

string SanitizeIpcId(const string rawId)
{
   string s = rawId;
   StringReplace(s, "\\", "_");
   StringReplace(s, "/", "_");
   StringReplace(s, "\"", "");
   StringReplace(s, "\r", "");
   StringReplace(s, "\n", "");
   if(StringLen(s) > 48)
      s = StringSubstr(s, 0, 48);
   return s;
}

void LogIpcDiagnostic(const string opName, const int errCode, const string cmdId, const string outcome)
{
   g_ipcLastErrorCode = errCode;
   datetime nowG = TimeGMT();
   if(nowG - g_ipcLastErrLogTime >= 30)
   {
      g_ipcLastErrLogTime = nowG;
      g_ipcErrLogBurstCount = 0;
   }
   if(g_ipcErrLogBurstCount < 10)
   {
      g_ipcErrLogBurstCount++;
      Print("CONFLUENCE AI IPC [", opName, "] id=", SanitizeIpcId(cmdId),
            " err=", errCode, " outcome=", outcome);
   }
}

bool WriteTextFile(const string relPath, const string body)
{
   int handle = FileOpen(relPath, FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(handle == INVALID_HANDLE)
      return false;
   uint written = FileWriteString(handle, body);
   FileFlush(handle);
   FileClose(handle);
   return (written > 0 || StringLen(body) == 0);
}

bool AppendLineFile(const string relPath, const string line)
{
   int handle = FileOpen(relPath, FILE_READ | FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(handle == INVALID_HANDLE)
      return false;
   FileSeek(handle, 0, SEEK_END);
   uint written = FileWriteString(handle, line + "\n");
   FileFlush(handle);
   FileClose(handle);
   return (written > 0);
}

void PersistUncertainQuarantine(const string intentId, const string reason)
{
   g_uncertainQuarantine = true;
   string body = "{";
   body += "\"protocol_version\":\"" + BRIDGE_PROTOCOL_VER + "\",";
   body += "\"quarantine_active\":true,";
   body += "\"intent_id\":\"" + JsonEscape(intentId) + "\",";
   body += "\"reason\":\"" + JsonEscape(reason) + "\",";
   body += "\"ea_boot_id\":\"" + JsonEscape(g_eaBootId) + "\",";
   body += "\"updated_at_utc\":\"" + IsoUtcNow() + "\"";
   body += "}";
   WriteTextFile(InpBridgeSubdir + "\\state\\uncertain_quarantine.json", body);
}

void TripStorageFailClosed(const string reason)
{
   g_storageFailClosed = true;
   g_storageFailReason = reason;
   g_uncertainQuarantine = true;
   Print("CONFLUENCE AI V1.8.2 STORAGE FAIL-CLOSED: ", reason);
   PersistUncertainQuarantine("storage_error", reason);
}

//+------------------------------------------------------------------+
//| Single Executing EA Instance Enforcement (Section 1 Item 8)      |
//+------------------------------------------------------------------+
bool IsChartStillOpen(const long targetChartId)
{
   if(targetChartId <= 0) return false;
   long cid = ChartFirst();
   while(cid >= 0)
   {
      if(cid == targetChartId) return true;
      cid = ChartNext(cid);
   }
   return false;
}

bool AcquireSingleInstanceLock()
{
   g_mutexVarName = "CAI_V182_LOCK_" + InpAuthorizedSymbol;
   long myChart = ChartID();

   if(GlobalVariableCheck(g_mutexVarName))
   {
      long ownerChart = (long)GlobalVariableGet(g_mutexVarName);
      if(ownerChart != myChart && IsChartStillOpen(ownerChart))
      {
         string blockJson = "{";
         blockJson += "\"protocol_version\":\"" + BRIDGE_PROTOCOL_VER + "\",";
         blockJson += "\"blocked_at_utc\":\"" + IsoUtcNow() + "\",";
         blockJson += "\"symbol\":\"" + JsonEscape(InpAuthorizedSymbol) + "\",";
         blockJson += "\"owner_chart_id\":" + IntegerToString(ownerChart) + ",";
         blockJson += "\"duplicate_chart_id\":" + IntegerToString(myChart);
         blockJson += "}";
         WriteTextFile(InpBridgeSubdir + "\\state\\duplicate_instance_blocked.json", blockJson);
         Print("CONFLUENCE AI V1.8.2 BLOCKED: Another active EA instance already holds ", g_mutexVarName,
               " (owner ChartID=", ownerChart, ", this ChartID=", myChart, "). Refusing duplicate execution.");
         g_singleInstanceLocked = false;
         return false;
      }
   }

   GlobalVariableTemp(g_mutexVarName);
   if(GlobalVariableSet(g_mutexVarName, (double)myChart) == 0)
   {
      Print("CONFLUENCE AI V1.8.2 FAIL-CLOSED: Could not acquire terminal mutex ", g_mutexVarName);
      g_singleInstanceLocked = false;
      return false;
   }

   string lockBody = "{";
   lockBody += "\"protocol_version\":\"" + BRIDGE_PROTOCOL_VER + "\",";
   lockBody += "\"symbol\":\"" + JsonEscape(InpAuthorizedSymbol) + "\",";
   lockBody += "\"chart_id\":" + IntegerToString(myChart) + ",";
   lockBody += "\"ea_boot_id\":\"" + JsonEscape(g_eaBootId) + "\",";
   lockBody += "\"acquired_at_utc\":\"" + IsoUtcNow() + "\"";
   lockBody += "}";
   if(!WriteTextFile(InpBridgeSubdir + "\\state\\ea_instance.lock", lockBody))
   {
      GlobalVariableDel(g_mutexVarName);
      g_singleInstanceLocked = false;
      return false;
   }

   g_singleInstanceLocked = true;
   return true;
}

bool VerifySingleInstanceStillOwned()
{
   if(!g_singleInstanceLocked || g_mutexVarName == "")
      return false;
   if(!GlobalVariableCheck(g_mutexVarName))
      return false;
   return ((long)GlobalVariableGet(g_mutexVarName) == ChartID());
}

void ReleaseSingleInstanceLock()
{
   if(g_singleInstanceLocked && g_mutexVarName != "" && GlobalVariableCheck(g_mutexVarName))
   {
      if((long)GlobalVariableGet(g_mutexVarName) == ChartID())
      {
         GlobalVariableDel(g_mutexVarName);
         FileDelete(InpBridgeSubdir + "\\state\\ea_instance.lock");
      }
   }
   g_singleInstanceLocked = false;
}

//+------------------------------------------------------------------+
//| Strict Key=Value Parser (rejects malformed or duplicate keys)    |
//+------------------------------------------------------------------+
bool ParseStrictKeyValue(const string body, string &keys[], string &vals[])
{
   ArrayResize(keys, 0);
   ArrayResize(vals, 0);
   string lines[];
   int count = StringSplit(body, '\n', lines);
   for(int i = 0; i < count; i++)
   {
      string line = lines[i];
      StringReplace(line, "\r", "");
      if(line == "") continue;
      int eq = StringFind(line, "=");
      if(eq <= 0) return false;
      string k = StringSubstr(line, 0, eq);
      string v = StringSubstr(line, eq + 1);
      StringTrimLeft(k);
      StringTrimRight(k);
      if(k == "") return false;
      int n = ArraySize(keys);
      for(int j = 0; j < n; j++)
         if(keys[j] == k)
            return false;
      ArrayResize(keys, n + 1);
      ArrayResize(vals, n + 1);
      keys[n] = k;
      vals[n] = v;
   }
   return (ArraySize(keys) > 0);
}

string LookupField(const string &keys[], const string &vals[], const string key, bool &found)
{
   found = false;
   int n = ArraySize(keys);
   for(int i = 0; i < n; i++)
   {
      if(keys[i] == key)
      {
         found = true;
         return vals[i];
      }
   }
   return "";
}

//+------------------------------------------------------------------+
//| Durable Restart-Safe Ledgers: Duplicates, Signals, Ownership,    |
//| Correlated AI Orders, Pre-Dispatch Grant Slots & Quarantine      |
//+------------------------------------------------------------------+
bool ArrayContainsStr(const string &arr[], const string needle)
{
   int n = ArraySize(arr);
   for(int i = 0; i < n; i++)
      if(arr[i] == needle) return true;
   return false;
}

void ArrayAppendStr(string &arr[], const string val)
{
   int n = ArraySize(arr);
   ArrayResize(arr, n + 1);
   arr[n] = val;
}

void LoadDurableState()
{
   ArrayResize(g_processedCommandIds, 0);
   ArrayResize(g_processedIntentIds, 0);
   ArrayResize(g_consumedSignalIds, 0);
   ArrayResize(g_ownedPositions, 0);
   ArrayResize(g_aiOrderRecords, 0);

   bool opened = false;
   string procText = ReadSmallFile(InpBridgeSubdir + "\\state\\processed_intents.log", opened);
   if(opened)
   {
      string lines[];
      int cnt = StringSplit(procText, '\n', lines);
      for(int i = 0; i < cnt; i++)
      {
         string cols[];
         if(StringSplit(lines[i], '\t', cols) >= 2)
         {
            if(cols[0] != "") ArrayAppendStr(g_processedCommandIds, cols[0]);
            if(cols[1] != "") ArrayAppendStr(g_processedIntentIds, cols[1]);
         }
      }
   }

   string sigText = ReadSmallFile(InpBridgeSubdir + "\\state\\consumed_signals.log", opened);
   if(opened)
   {
      string lines[];
      int cnt = StringSplit(sigText, '\n', lines);
      for(int i = 0; i < cnt; i++)
      {
         string s = lines[i];
         StringReplace(s, "\r", "");
         if(s != "") ArrayAppendStr(g_consumedSignalIds, s);
      }
   }

   string posText = ReadSmallFile(InpBridgeSubdir + "\\state\\ea_positions.tsv", opened);
   if(opened)
   {
      string lines[];
      int cnt = StringSplit(posText, '\n', lines);
      for(int i = 0; i < cnt; i++)
      {
         string cols[];
         int nCols = StringSplit(lines[i], '\t', cols);
         if(nCols >= 11)
         {
            int idx = ArraySize(g_ownedPositions);
            ArrayResize(g_ownedPositions, idx + 1);
            g_ownedPositions[idx].position_ticket     = (ulong)StringToInteger(cols[0]);
            g_ownedPositions[idx].position_identifier = (ulong)StringToInteger(cols[1]);
            g_ownedPositions[idx].deal_position_id    = (ulong)StringToInteger(cols[2]);
            g_ownedPositions[idx].symbol              = cols[3];
            g_ownedPositions[idx].magic               = StringToInteger(cols[4]);
            g_ownedPositions[idx].intent_id           = cols[5];
            g_ownedPositions[idx].signal_id           = cols[6];
            g_ownedPositions[idx].last_ai_vol         = StringToDouble(cols[7]);
            g_ownedPositions[idx].last_ai_sl          = StringToDouble(cols[8]);
            g_ownedPositions[idx].last_ai_tp          = StringToDouble(cols[9]);
            g_ownedPositions[idx].takeover_flag       = (int)StringToInteger(cols[10]);
         }
      }
   }

   // Load durable correlated AI orders & deals (replaces temporary g_inAiMutation flag!)
   string ordText = ReadSmallFile(InpBridgeSubdir + "\\state\\ea_ai_orders.log", opened);
   if(opened)
   {
      string lines[];
      int cnt = StringSplit(ordText, '\n', lines);
      for(int i = 0; i < cnt; i++)
      {
         string cols[];
         if(StringSplit(lines[i], '\t', cols) >= 8)
         {
            int idx = ArraySize(g_aiOrderRecords);
            ArrayResize(g_aiOrderRecords, idx + 1);
            g_aiOrderRecords[idx].order_ticket        = (ulong)StringToInteger(cols[0]);
            g_aiOrderRecords[idx].deal_ticket         = (ulong)StringToInteger(cols[1]);
            g_aiOrderRecords[idx].position_ticket     = (ulong)StringToInteger(cols[2]);
            g_aiOrderRecords[idx].position_identifier = (ulong)StringToInteger(cols[3]);
            g_aiOrderRecords[idx].action              = cols[4];
            g_aiOrderRecords[idx].exp_vol             = StringToDouble(cols[5]);
            g_aiOrderRecords[idx].exp_sl              = StringToDouble(cols[6]);
            g_aiOrderRecords[idx].exp_tp              = StringToDouble(cols[7]);
         }
      }
   }

   // 1. Load persisted uncertain-outcome quarantine across restarts (FAIL-CLOSED if unreadable or corrupted!)
   string qPath = InpBridgeSubdir + "\\state\\uncertain_quarantine.json";
   if(FileIsExist(qPath))
   {
      string qRaw = ReadSmallFile(qPath, opened);
      if(!opened || qRaw == "" ||
         StringFind(qRaw, "\"quarantine_active\":true") >= 0 ||
         StringFind(qRaw, "\"quarantine_active\": true") >= 0 ||
         StringFind(qRaw, "\"quarantine_active\"") < 0)
      {
         g_uncertainQuarantine = true;
         Print("CONFLUENCE AI V1.8.2 FAIL-CLOSED: Persisted uncertain quarantine active on restart.");
      }
   }

   // 2. Detect unreconciled in-flight intent across terminal restart -> FAIL-CLOSED QUARANTINE!
   string inflightPath = InpBridgeSubdir + "\\state\\inflight_intent.txt";
   if(FileIsExist(inflightPath))
   {
      string inflight = ReadSmallFile(inflightPath, opened);
      if(!opened || StringLen(inflight) > 0)
      {
         g_uncertainQuarantine = true;
         PersistUncertainQuarantine("restarted_inflight", "Unreconciled inflight_intent.txt present across restart");
         Print("CONFLUENCE AI V1.8.2 FAIL-CLOSED: Unreconciled inflight intent detected on restart: ", inflight);
      }
   }
}

bool PersistOwnedPositions()
{
   string body = "";
   int n = ArraySize(g_ownedPositions);
   for(int i = 0; i < n; i++)
   {
      body += StringFormat("%I64u\t%I64u\t%I64u\t%s\t%I64d\t%s\t%s\t%.6f\t%.6f\t%.6f\t%d\n",
                           g_ownedPositions[i].position_ticket,
                           g_ownedPositions[i].position_identifier,
                           g_ownedPositions[i].deal_position_id,
                           g_ownedPositions[i].symbol,
                           g_ownedPositions[i].magic,
                           g_ownedPositions[i].intent_id,
                           g_ownedPositions[i].signal_id,
                           g_ownedPositions[i].last_ai_vol,
                           g_ownedPositions[i].last_ai_sl,
                           g_ownedPositions[i].last_ai_tp,
                           g_ownedPositions[i].takeover_flag);
   }
   if(!WriteTextFile(InpBridgeSubdir + "\\state\\ea_positions.tsv", body))
   {
      TripStorageFailClosed("failed_writing_ea_positions_tsv");
      return false;
   }
   return true;
}

bool RecordCorrelatedAiOrder(
   const ulong orderTicket,
   const ulong dealTicket,
   const ulong posTicket,
   const ulong posId,
   const string action,
   const double expVol,
   const double expSl,
   const double expTp
)
{
   if(orderTicket == 0 && dealTicket == 0)
      return true;
   int idx = ArraySize(g_aiOrderRecords);
   ArrayResize(g_aiOrderRecords, idx + 1);
   g_aiOrderRecords[idx].order_ticket        = orderTicket;
   g_aiOrderRecords[idx].deal_ticket         = dealTicket;
   g_aiOrderRecords[idx].position_ticket     = posTicket;
   g_aiOrderRecords[idx].position_identifier = posId;
   g_aiOrderRecords[idx].action              = action;
   g_aiOrderRecords[idx].exp_vol             = expVol;
   g_aiOrderRecords[idx].exp_sl              = expSl;
   g_aiOrderRecords[idx].exp_tp              = expTp;

   string line = StringFormat("%I64u\t%I64u\t%I64u\t%I64u\t%s\t%.6f\t%.6f\t%.6f\t%s",
                              orderTicket, dealTicket, posTicket, posId, action,
                              expVol, expSl, expTp, IsoUtcNow());
   if(!AppendLineFile(InpBridgeSubdir + "\\state\\ea_ai_orders.log", line))
   {
      TripStorageFailClosed("failed_appending_ea_ai_orders_log");
      return false;
   }
   return true;
}

bool IsCorrelatedAiOrderOrDeal(const ulong orderTicket, const ulong dealTicket)
{
   int n = ArraySize(g_aiOrderRecords);
   for(int i = n - 1; i >= 0; i--)
   {
      if(orderTicket > 0 && g_aiOrderRecords[i].order_ticket == orderTicket) return true;
      if(dealTicket  > 0 && g_aiOrderRecords[i].deal_ticket  == dealTicket)  return true;
   }
   return false;
}

int FindOwnedPositionIndex(const ulong anyPosIdOrTicket)
{
   if(anyPosIdOrTicket == 0) return -1;
   int n = ArraySize(g_ownedPositions);
   for(int i = 0; i < n; i++)
   {
      if(g_ownedPositions[i].position_ticket == anyPosIdOrTicket ||
         g_ownedPositions[i].position_identifier == anyPosIdOrTicket ||
         g_ownedPositions[i].deal_position_id == anyPosIdOrTicket)
         return i;
   }
   return -1;
}

bool RecordProcessedDurable(const string cmdId, const string intentId, const string status)
{
   if(cmdId != "" && !ArrayContainsStr(g_processedCommandIds, cmdId))
      ArrayAppendStr(g_processedCommandIds, cmdId);
   if(intentId != "" && !ArrayContainsStr(g_processedIntentIds, intentId))
      ArrayAppendStr(g_processedIntentIds, intentId);
   if(!AppendLineFile(InpBridgeSubdir + "\\state\\processed_intents.log",
                      cmdId + "\t" + intentId + "\t" + status + "\t" + IsoUtcNow()))
   {
      TripStorageFailClosed("failed_appending_processed_intents_log");
      return false;
   }
   return true;
}

bool ConsumeSignalDurable(const string sigId)
{
   if(sigId == "" || ArrayContainsStr(g_consumedSignalIds, sigId))
      return true;
   ArrayAppendStr(g_consumedSignalIds, sigId);
   if(!AppendLineFile(InpBridgeSubdir + "\\state\\consumed_signals.log", sigId))
   {
      TripStorageFailClosed("failed_appending_consumed_signals_log");
      return false;
   }
   return true;
}

//+------------------------------------------------------------------+
//| Pre-Dispatch Grant Capacity Reservation Ledger (Section 1 Item 2)|
//+------------------------------------------------------------------+
int CountGrantReservedAndUsedSlots(const string grantId, bool &ioOk)
{
   ioOk = true;
   string relPath = InpBridgeSubdir + "\\state\\grant_reservations_" + grantId + ".log";
   if(!FileIsExist(relPath))
      return 0;
   bool opened = false;
   string raw = ReadSmallFile(relPath, opened);
   if(!opened)
   {
      ioOk = false;
      TripStorageFailClosed("unreadable_grant_reservations_log");
      return 999999; // Fail-closed!
   }
   string intents[];
   string states[];
   string lines[];
   int cnt = StringSplit(raw, '\n', lines);
   for(int i = 0; i < cnt; i++)
   {
      string cols[];
      if(StringSplit(lines[i], '\t', cols) < 2) continue;
      string iid = cols[0];
      string st  = cols[1];
      StringReplace(st, "\r", "");
      int found = -1;
      for(int j = 0; j < ArraySize(intents); j++)
         if(intents[j] == iid) { found = j; break; }
      if(found >= 0)
         states[found] = st;
      else
      {
         int n = ArraySize(intents);
         ArrayResize(intents, n + 1);
         ArrayResize(states, n + 1);
         intents[n] = iid;
         states[n]  = st;
      }
   }
   int activeCount = 0;
   for(int j = 0; j < ArraySize(states); j++)
      if(states[j] == "RESERVED" || states[j] == "FILLED")
         activeCount++;
   return activeCount;
}

bool RecordGrantReservationState(const string grantId, const string intentId, const string state)
{
   string relPath = InpBridgeSubdir + "\\state\\grant_reservations_" + grantId + ".log";
   if(!AppendLineFile(relPath, intentId + "\t" + state + "\t" + IsoUtcNow()))
   {
      TripStorageFailClosed("failed_writing_grant_reservation_" + state);
      return false;
   }
   return true;
}

//+------------------------------------------------------------------+
//| Fail-Closed Emergency Stop & Canonical Bridge Secret Loader      |
//+------------------------------------------------------------------+
bool LoadBridgeSecret()
{
   g_bridgeSecretLoaded = false;
   g_sharedSecret = "";
   bool opened = false;
   ResetLastError();
   string raw = ReadSmallFile(InpBridgeSubdir + "\\bridge_secret.txt", opened);
   int err = GetLastError();
   StringTrimLeft(raw);
   StringTrimRight(raw);
   if(!opened || StringLen(raw) < 32 || ContainsForbiddenChars(raw) || StringFind(raw, " ") >= 0)
   {
      LogIpcDiagnostic("load_bridge_secret", opened ? -31 : err, "bridge_secret.txt",
                       opened ? "malformed_or_short_secret" : "secret_file_unreadable");
      return false;
   }
   g_sharedSecret = raw;
   g_bridgeSecretLoaded = true;
   g_ipcLastErrorCode = 0;
   return true;
}

//+------------------------------------------------------------------+
//| Bounded Non-Trading Sandbox Extension & Read-Only History Probes |
//+------------------------------------------------------------------+
string ProbeSingleExtensionJson(const string probeFileName, const string wildcardMask)
{
   string probeDir = InpBridgeSubdir + "\\state\\diag_probe";
   string relPath  = probeDir + "\\" + probeFileName;
   string foundName = "";
   string foundWild = "";

   ResetLastError();
   long fh = FileFindFirst(probeDir + "\\" + probeFileName, foundName);
   int findErr = GetLastError();
   bool findOk = (fh != INVALID_HANDLE);
   if(findOk)
      FileFindClose(fh);

   ResetLastError();
   long fw = FileFindFirst(probeDir + "\\" + wildcardMask, foundWild);
   int wildErr = GetLastError();
   bool wildOk = (fw != INVALID_HANDLE);
   if(wildOk)
      FileFindClose(fw);

   ResetLastError();
   int hOpen = FileOpen(relPath, FILE_READ | FILE_TXT | FILE_ANSI | FILE_SHARE_READ | FILE_SHARE_WRITE);
   int openErr = GetLastError();
   bool openOk = (hOpen != INVALID_HANDLE);
   bool readOk = false;
   int readErr = 0;
   int readLen = 0;
   if(openOk)
   {
      ResetLastError();
      string line = FileReadString(hOpen);
      readErr = GetLastError();
      readLen = StringLen(line);
      readOk = (readLen > 0);
      FileClose(hOpen);
   }

   ResetLastError();
   bool delOk = FileDelete(relPath);
   int delErr = GetLastError();

   string j = "{";
   j += "\"file_name\":\"" + JsonEscape(probeFileName) + "\",";
   j += "\"wildcard_mask\":\"" + JsonEscape(wildcardMask) + "\",";
   j += "\"file_find_ok\":" + (findOk ? "true" : "false") + ",";
   j += "\"file_find_err\":" + IntegerToString(findErr) + ",";
   j += "\"file_find_wildcard_ok\":" + (wildOk ? "true" : "false") + ",";
   j += "\"file_find_wildcard_err\":" + IntegerToString(wildErr) + ",";
   j += "\"file_open_ok\":" + (openOk ? "true" : "false") + ",";
   j += "\"file_open_err\":" + IntegerToString(openErr) + ",";
   j += "\"file_read_ok\":" + (readOk ? "true" : "false") + ",";
   j += "\"file_read_err\":" + IntegerToString(readErr) + ",";
   j += "\"file_read_len\":" + IntegerToString(readLen) + ",";
   j += "\"file_delete_ok\":" + (delOk ? "true" : "false") + ",";
   j += "\"file_delete_err\":" + IntegerToString(delErr);
   j += "}";
   return j;
}

string RunIpcSandboxDiagnosticJson()
{
   string j = "{";
   j += "\"cmd_extension\":" + ProbeSingleExtensionJson("probe_ext.cmd", "*.cmd") + ",";
   j += "\"cmd_txt_extension\":" + ProbeSingleExtensionJson("probe_ext.cmd.txt", "*.cmd.txt") + ",";
   j += "\"bridge_secret_loaded\":" + (g_bridgeSecretLoaded ? "true" : "false") + ",";
   j += "\"broker_order_api_called\":false";
   j += "}";
   return j;
}

string RunReadOnlyHistoryAuditJson()
{
   datetime toTs   = TimeCurrent() + 120;
   datetime fromTs = toTs - 86400;
   bool selected = HistorySelect(fromTs, toTs);
   int totalOrders = selected ? HistoryOrdersTotal() : -1;
   int totalDeals  = selected ? HistoryDealsTotal()  : -1;
   int matchingOrders = 0;
   int matchingDeals  = 0;
   if(selected)
   {
      for(int i = 0; i < totalOrders; i++)
      {
         ulong ot = HistoryOrderGetTicket(i);
         if(ot > 0 && HistoryOrderGetInteger(ot, ORDER_MAGIC) == InpStrategyMagic)
            matchingOrders++;
      }
      for(int j = 0; j < totalDeals; j++)
      {
         ulong dt = HistoryDealGetTicket(j);
         if(dt > 0 && HistoryDealGetInteger(dt, DEAL_MAGIC) == InpStrategyMagic)
            matchingDeals++;
      }
   }
   string out = "{";
   out += "\"history_queried\":" + (selected ? "true" : "false") + ",";
   out += "\"window_from_server_epoch\":" + IntegerToString((long)fromTs) + ",";
   out += "\"window_to_server_epoch\":" + IntegerToString((long)toTs) + ",";
   out += "\"history_orders_total\":" + IntegerToString(totalOrders) + ",";
   out += "\"history_deals_total\":" + IntegerToString(totalDeals) + ",";
   out += "\"matching_magic_orders\":" + IntegerToString(matchingOrders) + ",";
   out += "\"matching_magic_deals\":" + IntegerToString(matchingDeals) + ",";
   out += "\"open_positions_total\":" + IntegerToString(PositionsTotal()) + ",";
   out += "\"pending_orders_total\":" + IntegerToString(OrdersTotal()) + ",";
   out += "\"broker_order_api_called\":false";
   out += "}";
   return out;
}

bool WriteHandshakeAck(
   const string hsId,
   const string nonce,
   const string status,
   const int errCode,
   const string message,
   const string sandboxProbeJson,
   const string historyAuditJson
)
{
   string respondedUtc = IsoUtcNow();
   string ackCanonical =
      "protocol_version=" + BRIDGE_PROTOCOL_VER +
      "|message_type=non_trading_ipc_handshake_ack" +
      "|handshake_id=" + hsId +
      "|nonce=" + nonce +
      "|ea_boot_id=" + g_eaBootId +
      "|ea_version=" + BRIDGE_EA_VERSION +
      "|status=" + status +
      "|error_code=" + IntegerToString(errCode) +
      "|bridge_secret_loaded=" + (g_bridgeSecretLoaded ? "true" : "false") +
      "|broker_order_api_called=false" +
      "|responded_at_utc=" + respondedUtc;

   string ackHmac = (g_bridgeSecretLoaded && g_sharedSecret != "") ? HmacSha256Hex(g_sharedSecret, ackCanonical) : "";

   string json = "{";
   json += "\"protocol_version\":\"" + BRIDGE_PROTOCOL_VER + "\",";
   json += "\"message_type\":\"non_trading_ipc_handshake_ack\",";
   json += "\"handshake_id\":\"" + JsonEscape(hsId) + "\",";
   json += "\"nonce\":\"" + JsonEscape(nonce) + "\",";
   json += "\"ea_boot_id\":\"" + JsonEscape(g_eaBootId) + "\",";
   json += "\"ea_version\":\"" + BRIDGE_EA_VERSION + "\",";
   json += "\"status\":\"" + JsonEscape(status) + "\",";
   json += "\"error_code\":" + IntegerToString(errCode) + ",";
   json += "\"message\":\"" + JsonEscape(message) + "\",";
   json += "\"bridge_secret_loaded\":" + (g_bridgeSecretLoaded ? "true" : "false") + ",";
   json += "\"broker_order_api_called\":false,";
   json += "\"responded_at_utc\":\"" + respondedUtc + "\",";
   json += "\"hmac_sha256\":\"" + ackHmac + "\"";
   if(sandboxProbeJson != "")
      json += ",\"sandbox_probe\":" + sandboxProbeJson;
   if(historyAuditJson != "")
      json += ",\"history_audit\":" + historyAuditJson;
   json += "}";

   string outRel = InpBridgeSubdir + "\\outbox\\" + SanitizeIpcId(hsId) + ".handshake.ack.json";
   ResetLastError();
   if(!WriteTextFile(outRel, json))
   {
      LogIpcDiagnostic("write_handshake_ack", GetLastError(), hsId, "ack_write_failed");
      return false;
   }
   return true;
}

//+------------------------------------------------------------------+
//| Dedicated Non-Trading Authenticated IPC Handshake Handler        |
//| Structurally incapable of invoking CTrade or OrderSend!          |
//+------------------------------------------------------------------+
void ProcessNonTradingHandshake(const string &k[], const string &v[], const string fallbackFile)
{
   bool f = false;
   string proto     = LookupField(k, v, "protocol_version", f);
   string msgType   = LookupField(k, v, "message_type", f);
   string hsId      = LookupField(k, v, "handshake_id", f);
   string nonce     = LookupField(k, v, "nonce", f);
   string expBoot   = LookupField(k, v, "expected_ea_boot_id", f);
   string runProbe  = LookupField(k, v, "run_sandbox_probe", f);
   string incHist   = LookupField(k, v, "include_history_audit", f);
   string issued    = LookupField(k, v, "issued_at_utc", f);
   string expires   = LookupField(k, v, "expires_at_utc", f);
   string sig       = LookupField(k, v, "hmac_sha256", f);

   string safeId = (hsId != "" ? hsId : SanitizeIpcId(fallbackFile));

   if(hsId == "" || StringLen(nonce) < 16 || ContainsForbiddenChars(hsId) || ContainsForbiddenChars(nonce))
   {
      LogIpcDiagnostic("handshake_parse", -102, safeId, "malformed_rejected");
      WriteHandshakeAck(safeId, nonce, "malformed_rejected", -102, "Missing or malformed handshake fields", "", "");
      return;
   }
   if(proto != BRIDGE_PROTOCOL_VER)
   {
      LogIpcDiagnostic("handshake_protocol", -103, hsId, "protocol_rejected");
      WriteHandshakeAck(hsId, nonce, "protocol_rejected", -103, "Protocol version mismatch", "", "");
      return;
   }
   if(!g_bridgeSecretLoaded || g_sharedSecret == "")
   {
      LogIpcDiagnostic("handshake_secret", -31, hsId, "secret_unloaded_rejected");
      WriteHandshakeAck(hsId, nonce, "secret_unloaded_rejected", -31, "Canonical bridge_secret.txt not loaded in EA", "", "");
      return;
   }
   if(ArrayContainsStr(g_seenHandshakeIds, hsId) || ArrayContainsStr(g_seenHandshakeNonces, nonce))
   {
      LogIpcDiagnostic("handshake_replay", -104, hsId, "replay_rejected");
      WriteHandshakeAck(hsId, nonce, "replay_rejected", -104, "Duplicate handshake_id or nonce rejected", "", "");
      return;
   }

   string canonical =
      "protocol_version=" + proto +
      "|message_type=" + msgType +
      "|handshake_id=" + hsId +
      "|nonce=" + nonce +
      "|expected_ea_boot_id=" + expBoot +
      "|run_sandbox_probe=" + runProbe +
      "|include_history_audit=" + incHist +
      "|issued_at_utc=" + issued +
      "|expires_at_utc=" + expires;

   if(HmacSha256Hex(g_sharedSecret, canonical) != sig)
   {
      LogIpcDiagnostic("handshake_auth", -2, hsId, "auth_rejected");
      WriteHandshakeAck(hsId, nonce, "auth_rejected", -2, "Handshake HMAC-SHA256 verification failed", "", "");
      return;
   }

   datetime issTs = ParseIsoUtc(issued);
   datetime expTs = ParseIsoUtc(expires);
   datetime nowG  = TimeGMT();
   if(issTs == 0 || expTs == 0 || expTs <= issTs || issTs > nowG + 30 || nowG >= expTs)
   {
      LogIpcDiagnostic("handshake_expiry", -14, hsId, "expired_rejected");
      WriteHandshakeAck(hsId, nonce, "expired_rejected", -14, "Handshake expired or invalid timestamp", "", "");
      return;
   }
   if(expBoot != g_eaBootId)
   {
      LogIpcDiagnostic("handshake_boot", -20, hsId, "boot_id_rejected");
      WriteHandshakeAck(hsId, nonce, "boot_id_rejected", -20, "Handshake expected_ea_boot_id does not match live EA boot", "", "");
      return;
   }

   ArrayAppendStr(g_seenHandshakeIds, hsId);
   ArrayAppendStr(g_seenHandshakeNonces, nonce);

   string probeJson = (runProbe == "true") ? RunIpcSandboxDiagnosticJson() : "";
   string histJson  = (incHist  == "true") ? RunReadOnlyHistoryAuditJson() : "";

   g_ipcHandshakeVerified = true;
   g_ipcLastHandshakeUtc  = IsoUtcNow();
   g_ipcLastErrorCode     = 0;

   WriteHandshakeAck(hsId, nonce, "handshake_ok", 0, "Authenticated non-trading IPC handshake verified", probeJson, histJson);
   WriteHeartbeat();
}

bool CheckEmergencyStopFailClosed()
{
   if(g_emergencyStop) return true;
   string flagPath = InpBridgeSubdir + "\\state\\emergency_stop.json";
   if(!FileIsExist(flagPath))
      return false;
   bool opened = false;
   string raw = ReadSmallFile(flagPath, opened);
   if(!opened || StringLen(raw) == 0)
   {
      g_emergencyStop = true;
      return true;
   }
   if(StringFind(raw, "\"emergency_stop_active\": true") >= 0 ||
      StringFind(raw, "\"emergency_stop_active\":true") >= 0 ||
      StringFind(raw, "\"emergency_stop_active\"") < 0)
   {
      g_emergencyStop = true;
      return true;
   }
   return false;
}

void PersistEmergencyStopFlag(const string reason)
{
   g_emergencyStop = true;
   string body = "{";
   body += "\"protocol_version\":\"" + BRIDGE_PROTOCOL_VER + "\",";
   body += "\"emergency_stop_active\":true,";
   body += "\"reason\":\"" + JsonEscape(reason) + "\",";
   body += "\"updated_at_utc\":\"" + IsoUtcNow() + "\"";
   body += "}";
   if(!WriteTextFile(InpBridgeSubdir + "\\state\\emergency_stop.json", body))
      TripStorageFailClosed("failed_writing_emergency_stop_json");
}

//+------------------------------------------------------------------+
//| EA-Side Active Signed Grant Verification (includes ea_boot_id!)  |
//+------------------------------------------------------------------+
bool ValidateActiveSignedGrant(
   const string reqGrantId,
   const string reqSessionId,
   const string reqAction,
   const string reqSymbol,
   const string currentFp,
   const double reqVolume,
   string &failReason,
   bool &outStaleBoot
)
{
   failReason = "";
   outStaleBoot = false;
   bool opened = false;
   string raw = ReadSmallFile(InpBridgeSubdir + "\\state\\active_grant.txt", opened);
   if(!opened || raw == "")
   {
      failReason = "No signed state/active_grant.txt present in EA";
      return false;
   }
   string k[], v[];
   if(!ParseStrictKeyValue(raw, k, v))
   {
      failReason = "Malformed or ambiguous active_grant.txt";
      return false;
   }
   bool f = false;
   string proto     = LookupField(k, v, "protocol_version", f);
   string grantId   = LookupField(k, v, "grant_id", f);
   string sessionId = LookupField(k, v, "session_id", f);
   string eaBootId  = LookupField(k, v, "ea_boot_id", f);
   string acctFp    = LookupField(k, v, "account_fingerprint", f);
   string termId    = LookupField(k, v, "terminal_identity", f);
   string authSym   = LookupField(k, v, "authorized_symbol", f);
   string stratVer  = LookupField(k, v, "strategy_version", f);
   string stratFp   = LookupField(k, v, "strategy_fingerprint", f);
   string riskFp    = LookupField(k, v, "risk_config_fingerprint", f);
   int    maxPos    = (int)StringToInteger(LookupField(k, v, "max_positions", f));
   int    maxEnt    = (int)StringToInteger(LookupField(k, v, "max_entries", f));
   double maxVol    = StringToDouble(LookupField(k, v, "max_volume_lots", f));
   string actsCsv   = LookupField(k, v, "permitted_actions_csv", f);
   string status    = LookupField(k, v, "status", f);
   string issued    = LookupField(k, v, "issued_at_utc", f);
   string expires   = LookupField(k, v, "expires_at_utc", f);
   string sig       = LookupField(k, v, "hmac_sha256", f);

   if(proto != BRIDGE_PROTOCOL_VER)
   {
      failReason = "Grant protocol_version mismatch";
      return false;
   }
   string canonical =
      "protocol_version=" + proto +
      "|grant_id=" + grantId +
      "|session_id=" + sessionId +
      "|ea_boot_id=" + eaBootId +
      "|account_fingerprint=" + acctFp +
      "|terminal_identity=" + termId +
      "|authorized_symbol=" + authSym +
      "|strategy_version=" + stratVer +
      "|strategy_fingerprint=" + stratFp +
      "|risk_config_fingerprint=" + riskFp +
      "|max_positions=" + IntegerToString(maxPos) +
      "|max_entries=" + IntegerToString(maxEnt) +
      "|max_volume_lots=" + DoubleToString(maxVol, 6) +
      "|permitted_actions_csv=" + actsCsv +
      "|status=" + status +
      "|issued_at_utc=" + issued +
      "|expires_at_utc=" + expires;

   if(g_sharedSecret == "" || HmacSha256Hex(g_sharedSecret, canonical) != sig)
   {
      failReason = "Active grant HMAC-SHA256 verification failed";
      return false;
   }
   // Stale-boot check: grant MUST match THIS EA boot lifetime (prevents post-restart resumption!)
   if(eaBootId == "" || eaBootId != g_eaBootId)
   {
      outStaleBoot = true;
      failReason = "Stale grant from prior EA/terminal boot (grant ea_boot_id != live " + g_eaBootId + ")";
      FileDelete(InpBridgeSubdir + "\\state\\active_grant.txt");
      return false;
   }
   if(status != "active")
   {
      failReason = "Active grant status is not active (" + status + ")";
      return false;
   }
   if(grantId != reqGrantId || sessionId != reqSessionId)
   {
      failReason = "Command grant_id or session_id does not match active grant";
      return false;
   }
   if(acctFp != currentFp)
   {
      failReason = "Active grant account_fingerprint does not match connected account";
      return false;
   }
   if(authSym != reqSymbol)
   {
      failReason = "Symbol does not match active grant authorized_symbol";
      return false;
   }
   datetime expTs = ParseIsoUtc(expires);
   if(expTs == 0 || TimeGMT() >= expTs)
   {
      failReason = "Active grant expired at EA boundary";
      return false;
   }
   if(StringFind("," + actsCsv + ",", "," + reqAction + ",") < 0)
   {
      failReason = "Action not permitted by active grant";
      return false;
   }
   if(reqAction == "market_buy" || reqAction == "market_sell")
   {
      if(maxVol <= 0.0 || reqVolume > maxVol + 1e-9)
      {
         failReason = "Submitted volume (" + DoubleToString(reqVolume, 4) + ") exceeds signed grant max_volume_lots (" + DoubleToString(maxVol, 4) + ")";
         return false;
      }
      bool ioOk = true;
      int reservedOrUsed = CountGrantReservedAndUsedSlots(grantId, ioOk);
      if(!ioOk)
      {
         failReason = "Grant reservation ledger unreadable (fail-closed)";
         return false;
      }
      if(reservedOrUsed >= maxEnt)
      {
         failReason = "Grant max_entries (used + reserved) limit reached at EA boundary";
         return false;
      }
      int openAiCount = 0;
      for(int i = 0; i < PositionsTotal(); i++)
      {
         ulong pt = PositionGetTicket(i);
         if(pt > 0 && PositionSelectByTicket(pt) && PositionGetInteger(POSITION_MAGIC) == InpStrategyMagic)
            openAiCount++;
      }
      if(openAiCount >= maxPos)
      {
         failReason = "Grant max_positions limit reached at EA boundary";
         return false;
      }
   }

   g_activeSessionId = sessionId;
   g_activeGrantId = grantId;
   return true;
}

//+------------------------------------------------------------------+
//| Independent 5-ID Broker Resolution (Section 1 Item 4)            |
//+------------------------------------------------------------------+
bool ResolveDealDetails(
   const ulong dealTicket,
   ulong &outDealPositionId,
   double &outCommission,
   double &outSwap,
   double &outFee,
   bool &outHasFinancials
)
{
   outDealPositionId = 0;
   outCommission = 0.0;
   outSwap = 0.0;
   outFee = 0.0;
   outHasFinancials = false;
   if(dealTicket == 0)
      return false;
   HistorySelect(TimeCurrent() - 86400, TimeCurrent() + 120);
   if(!HistoryDealSelect(dealTicket))
      return false;
   outDealPositionId = (ulong)HistoryDealGetInteger(dealTicket, DEAL_POSITION_ID);
   outCommission = HistoryDealGetDouble(dealTicket, DEAL_COMMISSION);
   outSwap       = HistoryDealGetDouble(dealTicket, DEAL_SWAP);
   outFee        = HistoryDealGetDouble(dealTicket, DEAL_FEE);
   outHasFinancials = true;
   return true;
}

bool ResolveLivePositionByIdentifier(
   const ulong dealPositionId,
   ulong &outPositionTicket,
   ulong &outPositionIdentifier
)
{
   outPositionTicket = 0;
   outPositionIdentifier = 0;
   if(dealPositionId == 0)
      return false;
   int total = PositionsTotal();
   for(int i = 0; i < total; i++)
   {
      ulong pt = PositionGetTicket(i);
      if(pt == 0 || !PositionSelectByTicket(pt)) continue;
      ulong pid = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
      if(pid == dealPositionId)
      {
         outPositionTicket = pt;
         outPositionIdentifier = pid;
         return true;
      }
   }
   return false;
}

//+------------------------------------------------------------------+
//| Write ACK JSON emitting all 5 distinct broker identifiers        |
//+------------------------------------------------------------------+
bool WriteAck(
   const string cmdId,
   const string intentId,
   const string status,
   const int retcode,
   const string message,
   const ulong orderTicket,
   const ulong dealTicket,
   const ulong posTicket,
   const ulong posIdentifier,
   const ulong dealPosId,
   const double execPrice,
   const double execVol,
   const double reqVol,
   const double sl,
   const double tp,
   const bool hasFinancials,
   const double commission,
   const double swap,
   const double fee
)
{
   string tradeMode = TradeModeString(AccountInfoInteger(ACCOUNT_TRADE_MODE));
   string fp = ComputeCurrentAccountFingerprint();
   string json = "{";
   json += "\"protocol_version\":\"" + BRIDGE_PROTOCOL_VER + "\",";
   json += "\"command_id\":\"" + JsonEscape(cmdId) + "\",";
   json += "\"intent_id\":\"" + JsonEscape(intentId) + "\",";
   json += "\"status\":\"" + JsonEscape(status) + "\",";
   json += "\"broker_retcode\":" + IntegerToString(retcode) + ",";
   json += "\"broker_message\":\"" + JsonEscape(message) + "\",";
   json += "\"order_ticket\":" + (orderTicket > 0 ? IntegerToString((long)orderTicket) : "null") + ",";
   json += "\"deal_ticket\":" + (dealTicket > 0 ? IntegerToString((long)dealTicket) : "null") + ",";
   json += "\"position_ticket\":" + (posTicket > 0 ? IntegerToString((long)posTicket) : "null") + ",";
   json += "\"position_identifier\":" + (posIdentifier > 0 ? IntegerToString((long)posIdentifier) : "null") + ",";
   json += "\"deal_position_id\":" + (dealPosId > 0 ? IntegerToString((long)dealPosId) : "null") + ",";
   json += "\"executed_price\":" + (execPrice > 0.0 ? DoubleToString(execPrice, _Digits) : "null") + ",";
   json += "\"executed_volume\":" + (execVol > 0.0 ? DoubleToString(execVol, 4) : "null") + ",";
   json += "\"requested_volume\":" + (reqVol > 0.0 ? DoubleToString(reqVol, 4) : "null") + ",";
   json += "\"stop_loss\":" + (sl > 0.0 ? DoubleToString(sl, _Digits) : "null") + ",";
   json += "\"take_profit\":" + (tp > 0.0 ? DoubleToString(tp, _Digits) : "null") + ",";
   json += "\"commission\":" + (hasFinancials ? DoubleToString(commission, 4) : "null") + ",";
   json += "\"swap\":" + (hasFinancials ? DoubleToString(swap, 4) : "null") + ",";
   json += "\"fee\":" + (hasFinancials ? DoubleToString(fee, 4) : "null") + ",";
   json += "\"account_trade_mode\":\"" + tradeMode + "\",";
   json += "\"account_fingerprint\":\"" + fp + "\",";
   json += "\"received_at_utc\":\"" + IsoUtcNow() + "\",";
   json += "\"preflight_only\":false";
   json += "}";

   if(!WriteTextFile(InpBridgeSubdir + "\\outbox\\" + cmdId + ".ack.json", json))
   {
      TripStorageFailClosed("failed_writing_ack_json:" + cmdId);
      return false;
   }
   return true;
}

//+------------------------------------------------------------------+
//| Publish state/heartbeat.json (5 distinct IDs, boot ID, lock)     |
//+------------------------------------------------------------------+
void WriteHeartbeat()
{
   g_heartbeatSeq++;
   long tradeMode = AccountInfoInteger(ACCOUNT_TRADE_MODE);
   long marginMode = AccountInfoInteger(ACCOUNT_MARGIN_MODE);
   long login = AccountInfoInteger(ACCOUNT_LOGIN);
   string server = AccountInfoString(ACCOUNT_SERVER);
   g_accountFp = ComputeCurrentAccountFingerprint();

   MqlTick latestTick;
   bool hasTick = SymbolInfoTick(InpAuthorizedSymbol, latestTick);
   double bid = hasTick ? latestTick.bid : SymbolInfoDouble(InpAuthorizedSymbol, SYMBOL_BID);
   double ask = hasTick ? latestTick.ask : SymbolInfoDouble(InpAuthorizedSymbol, SYMBOL_ASK);
   long spreadPts = SymbolInfoInteger(InpAuthorizedSymbol, SYMBOL_SPREAD);

   // 1. Open positions (emits BOTH POSITION_TICKET and POSITION_IDENTIFIER distinctly!)
   string posJson = "[";
   int totalPos = PositionsTotal();
   bool firstPos = true;
   for(int i = 0; i < totalPos; i++)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0 || !PositionSelectByTicket(ticket)) continue;
      if(!firstPos) posJson += ",";
      firstPos = false;
      ulong posId = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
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
      posJson += "\"position_identifier\":" + IntegerToString((long)posId) + ",";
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

   // 2. Actual pending orders
   string ordJson = "[";
   int totalOrd = OrdersTotal();
   bool firstOrd = true;
   for(int i = 0; i < totalOrd; i++)
   {
      ulong oTicket = OrderGetTicket(i);
      if(oTicket == 0 || !OrderSelect(oTicket)) continue;
      if(!firstOrd) ordJson += ",";
      firstOrd = false;
      ordJson += "{";
      ordJson += "\"order_ticket\":" + IntegerToString((long)oTicket) + ",";
      ordJson += "\"symbol\":\"" + JsonEscape(OrderGetString(ORDER_SYMBOL)) + "\",";
      ordJson += "\"order_type\":\"" + OrderTypeString(OrderGetInteger(ORDER_TYPE)) + "\",";
      ordJson += "\"magic_number\":" + IntegerToString(OrderGetInteger(ORDER_MAGIC)) + ",";
      ordJson += "\"volume_initial\":" + DoubleToString(OrderGetDouble(ORDER_VOLUME_INITIAL), 4) + ",";
      ordJson += "\"volume_current\":" + DoubleToString(OrderGetDouble(ORDER_VOLUME_CURRENT), 4) + ",";
      ordJson += "\"price_open\":" + DoubleToString(OrderGetDouble(ORDER_PRICE_OPEN), _Digits) + ",";
      ordJson += "\"stop_loss\":" + DoubleToString(OrderGetDouble(ORDER_SL), _Digits) + ",";
      ordJson += "\"take_profit\":" + DoubleToString(OrderGetDouble(ORDER_TP), _Digits) + ",";
      ordJson += "\"comment\":\"" + JsonEscape(OrderGetString(ORDER_COMMENT)) + "\"";
      ordJson += "}";
   }
   ordJson += "]";

   // 3. Recent broker deal history (distinguishes deal_ticket, order_ticket, deal_position_id, live position_ticket!)
   string dealJson = "[";
   if(HistorySelect(TimeCurrent() - 86400, TimeCurrent() + 120))
   {
      int dTotal = HistoryDealsTotal();
      int startIdx = MathMax(0, dTotal - 20);
      bool firstDeal = true;
      for(int i = startIdx; i < dTotal; i++)
      {
         ulong dTicket = HistoryDealGetTicket(i);
         if(dTicket == 0) continue;
         if(!firstDeal) dealJson += ",";
         firstDeal = false;
         ulong dPosId = (ulong)HistoryDealGetInteger(dTicket, DEAL_POSITION_ID);
         ulong livePt = 0, livePid = 0;
         ResolveLivePositionByIdentifier(dPosId, livePt, livePid);
         dealJson += "{";
         dealJson += "\"deal_ticket\":" + IntegerToString((long)dTicket) + ",";
         dealJson += "\"order_ticket\":" + IntegerToString((long)HistoryDealGetInteger(dTicket, DEAL_ORDER)) + ",";
         dealJson += "\"deal_position_id\":" + IntegerToString((long)dPosId) + ",";
         dealJson += "\"position_identifier\":" + IntegerToString((long)dPosId) + ",";
         dealJson += "\"position_ticket\":" + (livePt > 0 ? IntegerToString((long)livePt) : "null") + ",";
         dealJson += "\"symbol\":\"" + JsonEscape(HistoryDealGetString(dTicket, DEAL_SYMBOL)) + "\",";
         dealJson += "\"deal_reason\":\"" + DealReasonString(HistoryDealGetInteger(dTicket, DEAL_REASON)) + "\",";
         dealJson += "\"deal_entry\":\"" + DealEntryString(HistoryDealGetInteger(dTicket, DEAL_ENTRY)) + "\",";
         dealJson += "\"volume\":" + DoubleToString(HistoryDealGetDouble(dTicket, DEAL_VOLUME), 4) + ",";
         dealJson += "\"price\":" + DoubleToString(HistoryDealGetDouble(dTicket, DEAL_PRICE), _Digits) + ",";
         dealJson += "\"commission\":" + DoubleToString(HistoryDealGetDouble(dTicket, DEAL_COMMISSION), 4) + ",";
         dealJson += "\"swap\":" + DoubleToString(HistoryDealGetDouble(dTicket, DEAL_SWAP), 4) + ",";
         dealJson += "\"fee\":" + DoubleToString(HistoryDealGetDouble(dTicket, DEAL_FEE), 4) + ",";
         dealJson += "\"profit\":" + DoubleToString(HistoryDealGetDouble(dTicket, DEAL_PROFIT), 2) + ",";
         dealJson += "\"time_msc\":" + IntegerToString(HistoryDealGetInteger(dTicket, DEAL_TIME_MSC));
         dealJson += "}";
      }
   }
   dealJson += "]";

   string json = "{";
   json += "\"protocol_version\":\"" + BRIDGE_PROTOCOL_VER + "\",";
   json += "\"ea_name\":\"ConfluenceAI_ExecutionBridge\",";
   json += "\"ea_version\":\"" + BRIDGE_EA_VERSION + "\",";
   json += "\"ea_boot_id\":\"" + JsonEscape(g_eaBootId) + "\",";
   json += "\"ea_chart_id\":" + IntegerToString(ChartID()) + ",";
   json += "\"single_instance_locked\":" + (VerifySingleInstanceStillOwned() ? "true" : "false") + ",";
   json += "\"storage_fail_closed\":" + (g_storageFailClosed ? "true" : "false") + ",";
   long exeMode = SymbolInfoInteger(InpAuthorizedSymbol, SYMBOL_TRADE_EXEMODE);
   string exeModeStr = (exeMode == SYMBOL_TRADE_EXECUTION_REQUEST) ? "REQUEST" :
                       (exeMode == SYMBOL_TRADE_EXECUTION_INSTANT) ? "INSTANT" :
                       (exeMode == SYMBOL_TRADE_EXECUTION_MARKET)  ? "MARKET"  :
                       (exeMode == SYMBOL_TRADE_EXECUTION_EXCHANGE)? "EXCHANGE": "UNKNOWN";
   json += "\"trade_exemode\":\"" + exeModeStr + "\",";
   json += "\"heartbeat_seq\":" + IntegerToString(g_heartbeatSeq) + ",";
   json += "\"session_id\":\"" + JsonEscape(g_activeSessionId) + "\",";
   json += "\"active_grant_id\":\"" + JsonEscape(g_activeGrantId) + "\",";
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
   json += "\"bid\":" + (hasTick ? DoubleToString(bid, _Digits) : "null") + ",";
   json += "\"ask\":" + (hasTick ? DoubleToString(ask, _Digits) : "null") + ",";
   json += "\"spread_points\":" + IntegerToString(spreadPts) + ",";
   json += "\"quote_time_msc\":" + (hasTick ? IntegerToString(latestTick.time_msc) : "null") + ",";
   json += "\"quote_time_utc\":" + (hasTick ? ("\"" + IsoUtcFromEpoch(latestTick.time) + "\"") : "null") + ",";
   long srvEpoch = (long)TimeTradeServer();
   long gmtEpoch = (long)TimeGMT();
   json += "\"server_time_epoch\":" + IntegerToString(srvEpoch) + ",";
   json += "\"gmt_time_epoch\":" + IntegerToString(gmtEpoch) + ",";
   json += "\"quote_age_server_sec\":" + (hasTick ? IntegerToString(srvEpoch - (long)latestTick.time) : "null") + ",";
   json += "\"open_positions\":" + posJson + ",";
   json += "\"pending_orders\":" + ordJson + ",";
   json += "\"recent_deals\":" + dealJson + ",";
   json += "\"emergency_stop_active\":" + (g_emergencyStop ? "true" : "false") + ",";
   json += "\"uncertain_quarantine_active\":" + (g_uncertainQuarantine ? "true" : "false") + ",";
   json += "\"bridge_secret_loaded\":" + (g_bridgeSecretLoaded ? "true" : "false") + ",";
   json += "\"ipc_handshake_verified\":" + (g_ipcHandshakeVerified ? "true" : "false") + ",";
   json += "\"ipc_last_error_code\":" + IntegerToString(g_ipcLastErrorCode) + ",";
   json += "\"ipc_last_successful_handshake_utc\":" + (g_ipcLastHandshakeUtc != "" ? ("\"" + g_ipcLastHandshakeUtc + "\"") : "null");
   json += "}";

   WriteTextFile(InpBridgeSubdir + "\\state\\heartbeat.json", json);
   g_lastHeartbeat = TimeGMT();
}

//+------------------------------------------------------------------+
//| Continuous Account-Switch Monitor inside EA                      |
//+------------------------------------------------------------------+
void CheckAccountIdentityContinuity()
{
   long login = AccountInfoInteger(ACCOUNT_LOGIN);
   string server = AccountInfoString(ACCOUNT_SERVER);
   long mode = AccountInfoInteger(ACCOUNT_TRADE_MODE);
   bool switched = (g_lastLogin != -1) &&
                   (login != g_lastLogin || server != g_lastServer || mode != g_lastTradeMode);
   if(switched || mode != ACCOUNT_TRADE_MODE_DEMO)
   {
      if(switched)
      {
         g_activeGrantId = "";
         g_activeSessionId = "";
         FileDelete(InpBridgeSubdir + "\\state\\active_grant.txt");
         g_txSequence++;
         string ev = "{";
         ev += "\"protocol_version\":\"" + BRIDGE_PROTOCOL_VER + "\",";
         ev += "\"event_type\":\"account_switched\",";
         ev += "\"event_utc\":\"" + IsoUtcNow() + "\",";
         ev += "\"account_trade_mode\":\"" + TradeModeString(mode) + "\",";
         ev += "\"account_fingerprint\":\"" + ComputeCurrentAccountFingerprint() + "\"";
         ev += "}";
         WriteTextFile(StringFormat("%s\\transactions\\tx_%I64d_%d.json", InpBridgeSubdir, (long)TimeGMT(), g_txSequence), ev);
      }
      g_lastLogin = login;
      g_lastServer = server;
      g_lastTradeMode = mode;
      WriteHeartbeat();
   }
   else if(g_lastLogin == -1)
   {
      g_lastLogin = login;
      g_lastServer = server;
      g_lastTradeMode = mode;
   }
}

//+------------------------------------------------------------------+
//| Execute ONE Strictly Validated Signed Command                    |
//+------------------------------------------------------------------+
void ProcessCommandFile(const string fileName)
{
   // Strictly refuse any file not ending with canonical .cmd.txt (NEVER process legacy .cmd!)
   int fnLen = StringLen(fileName);
   if(fnLen <= 8 || StringSubstr(fileName, fnLen - 8) != ".cmd.txt")
   {
      LogIpcDiagnostic("filter_extension", -105, fileName, "non_canonical_extension_ignored");
      return;
   }

   string relPath = InpBridgeSubdir + "\\inbox\\" + fileName;
   bool opened = false;
   ResetLastError();
   string body = ReadSmallFile(relPath, opened);
   int openErr = GetLastError();
   ResetLastError();
   bool deleted = FileDelete(relPath);
   int delErr = GetLastError();
   if(!opened)
   {
      LogIpcDiagnostic("file_open_inbox", openErr, fileName, "read_failed");
      return;
   }
   if(!deleted)
   {
      LogIpcDiagnostic("file_delete_inbox", delErr, fileName, "delete_failed");
   }
   if(body == "")
   {
      LogIpcDiagnostic("file_read_inbox", -101, fileName, "empty_body");
      return;
   }

   string k[], v[];
   if(!ParseStrictKeyValue(body, k, v))
   {
      LogIpcDiagnostic("parse_kv", -101, fileName, "malformed_rejected");
      WriteAck(fileName, "", "malformed_rejected", -101, "Malformed or duplicate-key command file rejected",
               0, 0, 0, 0, 0, 0, 0, 0, 0, 0, false, 0, 0, 0);
      return;
   }

   // Dedicated non-trading authenticated IPC handshake branch (returns BEFORE any trading code!)
   bool mtFound = false;
   string msgType = LookupField(k, v, "message_type", mtFound);
   if(mtFound && msgType == "non_trading_ipc_handshake")
   {
      ProcessNonTradingHandshake(k, v, fileName);
      return;
   }

   bool f = false;
   string proto   = LookupField(k, v, "protocol_version", f);
   string cmdId   = LookupField(k, v, "command_id", f);
   string intent  = LookupField(k, v, "intent_id", f);
   string sessId  = LookupField(k, v, "session_id", f);
   string grantId = LookupField(k, v, "grant_id", f);
   string action  = LookupField(k, v, "action", f);
   string symbol  = LookupField(k, v, "symbol", f);
   string expMode = LookupField(k, v, "expected_trade_mode", f);
   string expFp   = LookupField(k, v, "expected_account_fingerprint", f);
   long   magic   = StringToInteger(LookupField(k, v, "magic_number", f));
   string stratV  = LookupField(k, v, "strategy_version", f);
   string sigId   = LookupField(k, v, "signal_id", f);
   double vol     = StringToDouble(LookupField(k, v, "volume", f));
   double sl      = StringToDouble(LookupField(k, v, "stop_loss", f));
   double tp      = StringToDouble(LookupField(k, v, "take_profit", f));
   ulong  ticket  = (ulong)StringToInteger(LookupField(k, v, "position_ticket", f));
   ulong  posIdIn = (ulong)StringToInteger(LookupField(k, v, "position_identifier", f));
   int    devPts  = (int)StringToInteger(LookupField(k, v, "max_deviation_points", f));
   double sigRef  = StringToDouble(LookupField(k, v, "signal_reference_price", f));
   double maxDrft = StringToDouble(LookupField(k, v, "max_price_drift_price", f));
   double maxSprd = StringToDouble(LookupField(k, v, "max_spread_price", f));
   double maxRisk = StringToDouble(LookupField(k, v, "max_planned_risk_usd", f));
   double costBuf = StringToDouble(LookupField(k, v, "cost_buffer_per_lot_usd", f));
   string comment = LookupField(k, v, "comment", f);
   string issued  = LookupField(k, v, "issued_at_utc", f);
   string expires = LookupField(k, v, "expires_at_utc", f);
   string sig     = LookupField(k, v, "hmac_sha256", f);

   if(cmdId == "" || intent == "" || ContainsForbiddenChars(cmdId) || ContainsForbiddenChars(comment))
   {
      WriteAck(cmdId != "" ? cmdId : fileName, intent, "malformed_rejected", -102,
               "Missing required identifiers or forbidden characters in command",
               0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   if(proto != BRIDGE_PROTOCOL_VER)
   {
      WriteAck(cmdId, intent, "protocol_rejected", -103, "Protocol version mismatch",
               0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   if(ArrayContainsStr(g_processedCommandIds, cmdId) || ArrayContainsStr(g_processedIntentIds, intent))
   {
      WriteAck(cmdId, intent, "duplicate_rejected", -1, "Duplicate command_id or intent_id rejected (durable)",
               0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   if(action == "emergency_stop")
   {
      PersistEmergencyStopFlag("command_emergency_stop:" + cmdId);
      RecordProcessedDurable(cmdId, intent, "emergency_acknowledged");
      WriteAck(cmdId, intent, "emergency_acknowledged", 0, "Emergency stop persisted in EA",
               0, 0, 0, 0, 0, 0, 0, 0, 0, 0, false, 0, 0, 0);
      WriteHeartbeat();
      return;
   }

   // Gate 0: Single-instance lock & fail-closed storage integrity
   if(!VerifySingleInstanceStillOwned())
   {
      RecordProcessedDurable(cmdId, intent, "rejected");
      WriteAck(cmdId, intent, "rejected", -22, "Single executing EA instance mutex lost; refusing execution",
               0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }
   if(g_storageFailClosed)
   {
      WriteAck(cmdId, intent, "storage_fail_closed_rejected", -21,
               "EA storage fail-closed active: " + g_storageFailReason,
               0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   // Gate 1: Full-field HMAC-SHA256 authentication (all 26 execution fields incl. Phase D boundary guards!)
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
      "|strategy_version=" + stratV +
      "|signal_id=" + sigId +
      "|volume=" + DoubleToString(vol, 6) +
      "|stop_loss=" + DoubleToString(sl, 6) +
      "|take_profit=" + DoubleToString(tp, 6) +
      "|position_ticket=" + IntegerToString((long)ticket) +
      "|position_identifier=" + IntegerToString((long)posIdIn) +
      "|max_deviation_points=" + IntegerToString(devPts) +
      "|signal_reference_price=" + DoubleToString(sigRef, 6) +
      "|max_price_drift_price=" + DoubleToString(maxDrft, 6) +
      "|max_spread_price=" + DoubleToString(maxSprd, 6) +
      "|max_planned_risk_usd=" + DoubleToString(maxRisk, 6) +
      "|cost_buffer_per_lot_usd=" + DoubleToString(costBuf, 6) +
      "|comment=" + comment +
      "|issued_at_utc=" + issued +
      "|expires_at_utc=" + expires;

   if(g_sharedSecret == "" || HmacSha256Hex(g_sharedSecret, canonical) != sig)
   {
      RecordProcessedDurable(cmdId, intent, "auth_rejected");
      WriteAck(cmdId, intent, "auth_rejected", -2, "Full-field HMAC-SHA256 authentication failed",
               0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   // Gate 2: Timestamp & expiration check
   datetime issTs = ParseIsoUtc(issued);
   datetime expTs = ParseIsoUtc(expires);
   datetime nowGmt = TimeGMT();
   if(issTs == 0 || expTs == 0 || expTs <= issTs || issTs > nowGmt + 30 || nowGmt >= expTs)
   {
      RecordProcessedDurable(cmdId, intent, "expired_rejected");
      WriteAck(cmdId, intent, "expired_rejected", -14, "Command expired or invalid timestamp window",
               0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   // Gate 3: Authoritative DEMO account verification immediately before mutation
   long actualTradeMode = AccountInfoInteger(ACCOUNT_TRADE_MODE);
   if(actualTradeMode != ACCOUNT_TRADE_MODE_DEMO || expMode != "DEMO")
   {
      RecordProcessedDurable(cmdId, intent, "account_mode_rejected");
      WriteAck(cmdId, intent, "account_mode_rejected", -3, "BLOCKED: Connected MT5 account is NOT DEMO",
               0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   string currentFp = ComputeCurrentAccountFingerprint();
   if(currentFp != expFp)
   {
      RecordProcessedDurable(cmdId, intent, "account_mode_rejected");
      WriteAck(cmdId, intent, "account_mode_rejected", -4, "BLOCKED: Account fingerprint mismatch",
               0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   // Gate 4: Fail-closed emergency stop, uncertain quarantine, and InpExecutionEnabled check
   if(!InpExecutionEnabled || g_uncertainQuarantine || CheckEmergencyStopFailClosed())
   {
      RecordProcessedDurable(cmdId, intent, "rejected");
      WriteAck(cmdId, intent, "rejected", -5, "Execution disabled, uncertain quarantine, or emergency stop active in EA",
               0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   // Gate 5: Exact symbol & magic match + EA-side active signed grant verification (with ea_boot_id!)
   if(symbol != InpAuthorizedSymbol || magic != InpStrategyMagic || devPts < 1 || devPts > 200)
   {
      RecordProcessedDurable(cmdId, intent, "rejected");
      WriteAck(cmdId, intent, "rejected", -6, "Symbol, magic number, or max_deviation_points invalid",
               0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   string grantErr = "";
   bool isStaleBoot = false;
   if(!ValidateActiveSignedGrant(grantId, sessId, action, symbol, currentFp, vol, grantErr, isStaleBoot))
   {
      string stCode = isStaleBoot ? "stale_boot_grant_rejected" : "grant_rejected";
      int retCode   = isStaleBoot ? -20 : -15;
      RecordProcessedDurable(cmdId, intent, stCode);
      WriteAck(cmdId, intent, stCode, retCode, "EA grant check failed: " + grantErr,
               0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   // Gate 6: Netting collision, consumed signal, durable ownership & manual takeover check inside EA
   bool isEntryAction = (action == "market_buy" || action == "market_sell");
   ulong targetLiveTicket = 0;
   ulong targetLivePosId  = 0;

   if(isEntryAction)
   {
      if(vol <= 0.0 || sl <= 0.0)
      {
         RecordProcessedDurable(cmdId, intent, "rejected");
         WriteAck(cmdId, intent, "rejected", -7, "Market entry requires positive volume and mandatory protective SL",
                  0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
      if(sigId != "" && ArrayContainsStr(g_consumedSignalIds, sigId))
      {
         RecordProcessedDurable(cmdId, intent, "manual_takeover_rejected");
         WriteAck(cmdId, intent, "manual_takeover_rejected", -16, "Signal already consumed or manually closed",
                  0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
      long mmode = AccountInfoInteger(ACCOUNT_MARGIN_MODE);
      if(mmode == ACCOUNT_MARGIN_MODE_RETAIL_NETTING || mmode == ACCOUNT_MARGIN_MODE_EXCHANGE)
      {
         for(int i = 0; i < PositionsTotal(); i++)
         {
            ulong pt = PositionGetTicket(i);
            if(pt > 0 && PositionSelectByTicket(pt) && PositionGetString(POSITION_SYMBOL) == symbol)
            {
               ulong pid = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
               int idx = FindOwnedPositionIndex(pid);
               if(idx < 0 || PositionGetInteger(POSITION_MAGIC) != InpStrategyMagic || g_ownedPositions[idx].takeover_flag != 0)
               {
                  RecordProcessedDurable(cmdId, intent, "netting_collision_rejected");
                  WriteAck(cmdId, intent, "netting_collision_rejected", -17,
                           "NETTING COLLISION BLOCKED inside EA: manual/unmanaged exposure exists on " + symbol,
                           0, 0, pt, pid, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
                  return;
               }
            }
         }
      }
   }
   else if(action == "modify_sl" || action == "modify_tp" || action == "close_position" || action == "partial_close")
   {
      bool selected = (ticket > 0 && PositionSelectByTicket(ticket));
      if(!selected && posIdIn > 0)
      {
         ulong foundPt = 0, foundPid = 0;
         if(ResolveLivePositionByIdentifier(posIdIn, foundPt, foundPid))
            selected = PositionSelectByTicket(foundPt);
      }
      if(!selected)
      {
         RecordProcessedDurable(cmdId, intent, "rejected");
         WriteAck(cmdId, intent, "rejected", -8, "Position ticket/identifier not found",
                  0, 0, ticket, posIdIn, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
      targetLiveTicket = (ulong)PositionGetInteger(POSITION_TICKET);
      targetLivePosId  = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
      int idx = FindOwnedPositionIndex(targetLivePosId);
      if(idx < 0) idx = FindOwnedPositionIndex(targetLiveTicket);
      if(PositionGetString(POSITION_SYMBOL) != symbol || PositionGetInteger(POSITION_MAGIC) != InpStrategyMagic || idx < 0)
      {
         RecordProcessedDurable(cmdId, intent, "manual_takeover_rejected");
         WriteAck(cmdId, intent, "manual_takeover_rejected", -18, "Position is unmanaged or not in durable EA ownership",
                  0, 0, targetLiveTicket, targetLivePosId, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
      double liveVol = PositionGetDouble(POSITION_VOLUME);
      double liveSl  = PositionGetDouble(POSITION_SL);
      double liveTp  = PositionGetDouble(POSITION_TP);
      if(g_ownedPositions[idx].takeover_flag != 0 ||
         MathAbs(liveVol - g_ownedPositions[idx].last_ai_vol) > 1e-5 ||
         MathAbs(liveSl  - g_ownedPositions[idx].last_ai_sl)  > _Point * 2.0 ||
         MathAbs(liveTp  - g_ownedPositions[idx].last_ai_tp)  > _Point * 2.0)
      {
         g_ownedPositions[idx].takeover_flag = 1;
         PersistOwnedPositions();
         RecordProcessedDurable(cmdId, intent, "manual_takeover_rejected");
         WriteAck(cmdId, intent, "manual_takeover_rejected", -19,
                  "HUMAN INTERVENTION PRECEDENCE inside EA: manual edit detected; outstanding AI command blocked",
                  0, 0, targetLiveTicket, targetLivePosId, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
   }

   // Gate 6B: Phase D Final Execution-Boundary Live Revalidation Immediately Before Broker Send
   // Refreshes executable bid/ask, verifies quote freshness, enforces $5 drift cap, enforces spread cap,
   // recalculates live planned risk against protective SL, and verifies actual OrderCalcMargin!
   double liveExecPrice = 0.0;
   if(isEntryAction)
   {
      if(!TerminalInfoInteger(TERMINAL_CONNECTED))
      {
         RecordProcessedDurable(cmdId, intent, "stale_quote_rejected");
         WriteAck(cmdId, intent, "stale_quote_rejected", -23,
                  "EA final-boundary check failed: terminal disconnected",
                  0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
      MqlTick liveTick;
      if(!SymbolInfoTick(symbol, liveTick) || liveTick.bid <= 0.0 || liveTick.ask <= 0.0 || liveTick.ask < liveTick.bid || liveTick.time <= 0 || liveTick.time_msc <= 0)
      {
         RecordProcessedDurable(cmdId, intent, "stale_quote_rejected");
         WriteAck(cmdId, intent, "stale_quote_rejected", -23,
                  "EA final-boundary check failed: unable to refresh valid executable quote",
                  0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
      long tickAgeSec = (long)TimeTradeServer() - (long)liveTick.time;
      if(tickAgeSec > 10 || tickAgeSec < -2)
      {
         RecordProcessedDurable(cmdId, intent, "stale_quote_rejected");
         WriteAck(cmdId, intent, "stale_quote_rejected", -23,
                  "EA final-boundary check failed: live quote stale (>10s) or future-skewed (<-2s): " + IntegerToString(tickAgeSec) + "s",
                  0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
      liveExecPrice = (action == "market_buy") ? liveTick.ask : liveTick.bid;
      double liveSpread = liveTick.ask - liveTick.bid;

      // Immutable signal_reference_price vs refreshed executable price drift guard ($5 cap preserved!)
      if(maxDrft > 0.0)
      {
         if(sigRef <= 0.0 || MathAbs(liveExecPrice - sigRef) > maxDrft + 1e-9)
         {
            RecordProcessedDurable(cmdId, intent, "drift_rejected");
            WriteAck(cmdId, intent, "drift_rejected", -24,
                     "EA final-boundary drift rejected: liveExec=" + DoubleToString(liveExecPrice, _Digits) +
                     " vs signalRef=" + DoubleToString(sigRef, _Digits) +
                     " exceeds maxDrift=" + DoubleToString(maxDrft, 2),
                     0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
            return;
         }
      }

      // Live spread guard
      if(maxSprd > 0.0 && liveSpread > maxSprd + 1e-9)
      {
         RecordProcessedDurable(cmdId, intent, "spread_rejected");
         WriteAck(cmdId, intent, "spread_rejected", -25,
                  "EA final-boundary spread rejected: liveSpread=" + DoubleToString(liveSpread, _Digits) +
                  " exceeds maxSpread=" + DoubleToString(maxSprd, _Digits),
                  0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }

      // Protective SL/TP side, broker stops/freeze distance & live planned-risk recalculation
      double stopDist = (action == "market_buy") ? (liveExecPrice - sl) : (sl - liveExecPrice);
      double symPoint = SymbolInfoDouble(symbol, SYMBOL_POINT);
      long stopsLvl   = SymbolInfoInteger(symbol, SYMBOL_TRADE_STOPS_LEVEL);
      long freezeLvl  = SymbolInfoInteger(symbol, SYMBOL_TRADE_FREEZE_LEVEL);
      double minStopDist = MathMax((double)stopsLvl, (double)freezeLvl) * symPoint + liveSpread;
      bool tpSideInvalid = (tp > 0.0) && ((action == "market_buy" && tp <= liveExecPrice) || (action == "market_sell" && tp >= liveExecPrice));
      if(stopDist <= 0.0 || stopDist + 1e-9 < minStopDist || tpSideInvalid)
      {
         RecordProcessedDurable(cmdId, intent, "risk_rejected");
         WriteAck(cmdId, intent, "risk_rejected", -26,
                  "EA final-boundary protective SL/TP invalid against refreshed quote " + DoubleToString(liveExecPrice, _Digits),
                  0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
      double tickSize = SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_SIZE);
      double tickVal  = SymbolInfoDouble(symbol, SYMBOL_TRADE_TICK_VALUE);
      if(tickSize <= 0.0 || tickVal <= 0.0)
      {
         RecordProcessedDurable(cmdId, intent, "risk_rejected");
         WriteAck(cmdId, intent, "risk_rejected", -26,
                  "EA final-boundary risk check failed: invalid broker tick_size/tick_value",
                  0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
      double cashPerUnit = tickVal / tickSize;
      double livePlannedRisk = ((stopDist * cashPerUnit) + costBuf) * vol;
      if(maxRisk > 0.0 && livePlannedRisk > maxRisk + 1e-6)
      {
         RecordProcessedDurable(cmdId, intent, "risk_rejected");
         WriteAck(cmdId, intent, "risk_rejected", -26,
                  "EA final-boundary planned risk exceeded: livePlannedRisk=$" + DoubleToString(livePlannedRisk, 2) +
                  " > maxPlannedRisk=$" + DoubleToString(maxRisk, 2),
                  0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }

      // Live actual broker margin verification (OrderCalcMargin + 20% free-margin buffer)
      ENUM_ORDER_TYPE mType = (action == "market_buy") ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
      double reqMargin = 0.0;
      if(!OrderCalcMargin(mType, symbol, vol, liveExecPrice, reqMargin) || reqMargin <= 0.0)
      {
         RecordProcessedDurable(cmdId, intent, "margin_rejected");
         WriteAck(cmdId, intent, "margin_rejected", -27,
                  "EA final-boundary OrderCalcMargin failed",
                  0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
      double freeMargin = AccountInfoDouble(ACCOUNT_MARGIN_FREE);
      if(freeMargin < reqMargin * 1.20)
      {
         RecordProcessedDurable(cmdId, intent, "margin_rejected");
         WriteAck(cmdId, intent, "margin_rejected", -27,
                  "EA final-boundary insufficient free margin: free=$" + DoubleToString(freeMargin, 2) +
                  " < 1.2x reqMargin=$" + DoubleToString(reqMargin * 1.20, 2),
                  0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
   }

   // Gate 7: PRE-DISPATCH GRANT CAPACITY RESERVATION & DURABLE IN-FLIGHT MARKER (fail closed on write error!)
   if(isEntryAction)
   {
      if(!RecordGrantReservationState(grantId, intent, "RESERVED"))
      {
         WriteAck(cmdId, intent, "storage_fail_closed_rejected", -21,
                  "Failed persisting pre-dispatch grant reservation; aborted before broker send",
                  0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
   }
   string inflightPath = InpBridgeSubdir + "\\state\\inflight_intent.txt";
   if(!WriteTextFile(inflightPath, cmdId + "\t" + intent + "\t" + grantId + "\t" + action + "\t" + IsoUtcNow()))
   {
      TripStorageFailClosed("failed_writing_inflight_intent_txt");
      WriteAck(cmdId, intent, "storage_fail_closed_rejected", -21,
               "Failed writing durable inflight_intent.txt; aborted before broker send",
               0, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   g_trade.SetExpertMagicNumber(InpStrategyMagic);
   // Preserve existing EA deviation ceiling (never silently widen past InpMaxDeviationPoints!)
   int effectiveDevPts = MathMin(devPts, InpMaxDeviationPoints);
   g_trade.SetDeviationInPoints(effectiveDevPts);

   bool ok = false;
   double targetSlForMut = sl;
   double targetTpForMut = tp;
   double targetVolForMut = vol;

   // Submit explicit refreshed executable quote price (NOT 0.0!)
   // NOTE: On SYMBOL_TRADE_EXECUTION_MARKET brokers, server fill matching may still experience slippage.
   if(action == "market_buy")
      ok = g_trade.Buy(vol, symbol, liveExecPrice, sl, tp, comment);
   else if(action == "market_sell")
      ok = g_trade.Sell(vol, symbol, liveExecPrice, sl, tp, comment);
   else if(action == "modify_sl" || action == "modify_tp")
   {
      double newSl = (action == "modify_sl") ? sl : PositionGetDouble(POSITION_SL);
      double newTp = (action == "modify_tp") ? tp : PositionGetDouble(POSITION_TP);
      double curVol = PositionGetDouble(POSITION_VOLUME);
      if(newSl <= 0.0)
      {
         RecordProcessedDurable(cmdId, intent, "rejected");
         bool ackOk = WriteAck(cmdId, intent, "rejected", -9, "Refused removing protective stop-loss",
                               0, 0, targetLiveTicket, targetLivePosId, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         if(ackOk && !g_storageFailClosed) FileDelete(inflightPath);
         return;
      }
      targetSlForMut = newSl;
      targetTpForMut = newTp;
      targetVolForMut = curVol;
      g_expectedMutActive    = true;
      g_expectedMutPosId     = targetLivePosId;
      g_expectedMutPosTicket = targetLiveTicket;
      g_expectedMutSl        = newSl;
      g_expectedMutTp        = newTp;
      g_expectedMutVol       = curVol;
      ok = g_trade.PositionModify(targetLiveTicket, newSl, newTp);
      g_expectedMutActive    = false;
   }
   else if(action == "close_position")
      ok = g_trade.PositionClose(targetLiveTicket);
   else if(action == "partial_close")
      ok = g_trade.PositionClosePartial(targetLiveTicket, vol);
   else if(action == "cancel_pending")
   {
      if(ticket == 0 || !OrderSelect(ticket) || OrderGetInteger(ORDER_MAGIC) != InpStrategyMagic || OrderGetString(ORDER_SYMBOL) != symbol)
      {
         RecordProcessedDurable(cmdId, intent, "rejected");
         bool ackOk = WriteAck(cmdId, intent, "rejected", -12, "Refused cancelling non-AI-owned pending order",
                               ticket, 0, 0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         if(ackOk && !g_storageFailClosed) FileDelete(inflightPath);
         return;
      }
      ok = g_trade.OrderDelete(ticket);
   }
   else
   {
      RecordProcessedDurable(cmdId, intent, "rejected");
      bool ackOk = WriteAck(cmdId, intent, "rejected", -13, "Unsupported action rejected explicitly",
                            0, 0, ticket, posIdIn, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      if(ackOk && !g_storageFailClosed) FileDelete(inflightPath);
      return;
   }

   int   ret         = (int)g_trade.ResultRetcode();
   ulong orderTicket = g_trade.ResultOrder();
   ulong dealTicket  = g_trade.ResultDeal();
   double execPrice  = g_trade.ResultPrice();
   double execVol    = g_trade.ResultVolume();

   // Independent 5-ID & financial reconciliation (NEVER assume order_ticket == position_ticket == position_identifier!)
   ulong dealPosId   = 0;
   ulong resolvedPt  = targetLiveTicket;
   ulong resolvedPid = targetLivePosId;
   double comm = 0.0, swp = 0.0, fee = 0.0;
   bool hasFin = false;
   if(dealTicket > 0)
   {
      if(ResolveDealDetails(dealTicket, dealPosId, comm, swp, fee, hasFin) && dealPosId > 0)
      {
         resolvedPid = dealPosId;
         ulong livePt = 0, livePid = 0;
         if(ResolveLivePositionByIdentifier(dealPosId, livePt, livePid))
         {
            resolvedPt  = livePt;
            resolvedPid = livePid;
         }
      }
   }

   // Record broker-returned order_ticket & deal_ticket in durable AI correlation ledger!
   RecordCorrelatedAiOrder(orderTicket, dealTicket, resolvedPt, resolvedPid, action, targetVolForMut, targetSlForMut, targetTpForMut);

   string status = "rejected";
   if(ret == TRADE_RETCODE_TIMEOUT || ret == TRADE_RETCODE_CONNECTION || !TerminalInfoInteger(TERMINAL_CONNECTED))
   {
      status = "uncertain_outcome";
      PersistUncertainQuarantine(intent, "broker_timeout_or_connection_loss");
   }
   else if(ok && ret == TRADE_RETCODE_PLACED)
   {
      status = "accepted";
   }
   else if(ok && ret == TRADE_RETCODE_DONE_PARTIAL)
   {
      status = "partial_fill";
   }
   else if(ok && ret == TRADE_RETCODE_DONE)
   {
      if(action == "modify_sl" || action == "modify_tp")
         status = "modified";
      else if(action == "close_position" || action == "partial_close")
         status = "closed";
      else if(action == "cancel_pending")
         status = "cancelled";
      else if(resolvedPt == 0 || resolvedPid == 0 || dealPosId == 0)
      {
         status = "uncertain_outcome";
         PersistUncertainQuarantine(intent, "fill_retcode_missing_resolved_position_ids");
      }
      else
         status = (execVol > 0.0 && execVol < vol - 1e-6) ? "partial_fill" : "filled";
   }

   // Finalize reservation, durable ownership, processed ledger, and ACK BEFORE clearing inflight_intent.txt!
   bool allReconciledCleanly = true;

   if(isEntryAction)
   {
      if(status == "filled" || status == "partial_fill")
      {
         allReconciledCleanly = allReconciledCleanly && RecordGrantReservationState(grantId, intent, "FILLED");
         allReconciledCleanly = allReconciledCleanly && ConsumeSignalDurable(sigId);
         int idx = FindOwnedPositionIndex(resolvedPid);
         if(idx < 0)
         {
            idx = ArraySize(g_ownedPositions);
            ArrayResize(g_ownedPositions, idx + 1);
         }
         g_ownedPositions[idx].position_ticket     = resolvedPt;
         g_ownedPositions[idx].position_identifier = resolvedPid;
         g_ownedPositions[idx].deal_position_id    = dealPosId;
         g_ownedPositions[idx].symbol              = symbol;
         g_ownedPositions[idx].magic               = InpStrategyMagic;
         g_ownedPositions[idx].intent_id           = intent;
         g_ownedPositions[idx].signal_id           = sigId;
         g_ownedPositions[idx].last_ai_vol         = execVol > 0.0 ? execVol : vol;
         g_ownedPositions[idx].last_ai_sl          = sl;
         g_ownedPositions[idx].last_ai_tp          = tp;
         g_ownedPositions[idx].takeover_flag       = 0;
         allReconciledCleanly = allReconciledCleanly && PersistOwnedPositions();
      }
      else if(status == "accepted" || status == "submitted" || status == "uncertain_outcome")
      {
         // KEEP reservation RESERVED and KEEP inflight_intent.txt until explicitly reconciled!
         allReconciledCleanly = false;
      }
      else
      {
         // Clean broker rejection -> release pre-dispatch reservation
         allReconciledCleanly = allReconciledCleanly && RecordGrantReservationState(grantId, intent, "RELEASED");
      }
   }
   else if(status == "modified" && resolvedPid > 0)
   {
      int idx = FindOwnedPositionIndex(resolvedPid);
      if(idx >= 0)
      {
         if(action == "modify_sl") g_ownedPositions[idx].last_ai_sl = targetSlForMut;
         if(action == "modify_tp") g_ownedPositions[idx].last_ai_tp = targetTpForMut;
         allReconciledCleanly = allReconciledCleanly && PersistOwnedPositions();
      }
   }
   else if(status == "closed" && resolvedPid > 0)
   {
      int idx = FindOwnedPositionIndex(resolvedPid);
      if(idx >= 0)
      {
         if(action == "partial_close" && PositionSelectByTicket(resolvedPt))
            g_ownedPositions[idx].last_ai_vol = PositionGetDouble(POSITION_VOLUME);
         else
            g_ownedPositions[idx].last_ai_vol = 0.0;
         allReconciledCleanly = allReconciledCleanly && PersistOwnedPositions();
      }
   }
   else if(status == "uncertain_outcome")
   {
      allReconciledCleanly = false;
   }

   allReconciledCleanly = allReconciledCleanly && RecordProcessedDurable(cmdId, intent, status);
   allReconciledCleanly = allReconciledCleanly && WriteAck(
      cmdId, intent, status, ret, g_trade.ResultRetcodeDescription(),
      orderTicket, dealTicket, resolvedPt, resolvedPid, dealPosId,
      execPrice, execVol, vol, sl, tp, hasFin, comm, swp, fee
   );

   // ONLY delete durable inflight_intent.txt when outcome, reservation, ownership, processed log & ACK ALL reconciled cleanly!
   if(allReconciledCleanly && !g_storageFailClosed && !g_uncertainQuarantine)
      FileDelete(inflightPath);

   WriteHeartbeat();
}

//+------------------------------------------------------------------+
//| Expert Lifecycle                                                 |
//+------------------------------------------------------------------+
int OnInit()
{
   g_terminalIdentity = TerminalInfoString(TERMINAL_DATA_PATH);
   g_eaBootId = StringFormat("eaboot-%I64d-%I64u-%I64d", (long)TimeGMT(), GetTickCount64(), ChartID());

   // Enforce single executing EA instance across the MT5 terminal!
   if(!AcquireSingleInstanceLock())
      return INIT_FAILED;

   // Prevent stale pre-restart grants from EVER resuming execution after EA or terminal restart!
   string grantPath = InpBridgeSubdir + "\\state\\active_grant.txt";
   if(FileIsExist(grantPath))
   {
      FileDelete(grantPath);
      string invBody = "{";
      invBody += "\"protocol_version\":\"" + BRIDGE_PROTOCOL_VER + "\",";
      invBody += "\"event\":\"stale_grant_invalidated_on_ea_restart\",";
      invBody += "\"new_ea_boot_id\":\"" + JsonEscape(g_eaBootId) + "\",";
      invBody += "\"invalidated_at_utc\":\"" + IsoUtcNow() + "\"";
      invBody += "}";
      WriteTextFile(InpBridgeSubdir + "\\state\\grant_invalidated_on_restart.json", invBody);
      Print("CONFLUENCE AI V1.9.2: Deleted pre-restart active_grant.txt; fresh boot authorization required.");
   }

   // Purge any pre-boot stale canonical .cmd.txt files in inbox/ BEFORE timer starts (never executes legacy .cmd!)
   string staleCmd = "";
   long staleSearch = FileFindFirst(InpBridgeSubdir + "\\inbox\\*.cmd.txt", staleCmd);
   int purgedCount = 0;
   if(staleSearch != INVALID_HANDLE)
   {
      do
      {
         FileDelete(InpBridgeSubdir + "\\inbox\\" + staleCmd);
         purgedCount++;
      }
      while(FileFindNext(staleSearch, staleCmd));
      FileFindClose(staleSearch);
   }
   if(purgedCount > 0)
   {
      string purgeBody = "{";
      purgeBody += "\"protocol_version\":\"" + BRIDGE_PROTOCOL_VER + "\",";
      purgeBody += "\"event\":\"stale_inbox_commands_purged_on_ea_boot\",";
      purgeBody += "\"new_ea_boot_id\":\"" + JsonEscape(g_eaBootId) + "\",";
      purgeBody += "\"purged_count\":" + IntegerToString(purgedCount) + ",";
      purgeBody += "\"purged_at_utc\":\"" + IsoUtcNow() + "\"";
      purgeBody += "}";
      WriteTextFile(InpBridgeSubdir + "\\state\\stale_commands_purged_on_boot.json", purgeBody);
      Print("CONFLUENCE AI V1.9.2b: Purged ", purgedCount, " pre-boot stale .cmd.txt command(s).");
   }

   LoadBridgeSecret();
   LoadDurableState();
   CheckEmergencyStopFailClosed();
   CheckAccountIdentityContinuity();
   EventSetMillisecondTimer(MathMax(250, InpPollMilliseconds));
   WriteHeartbeat();
   Print("CONFLUENCE AI V1.9.2b Bridge initialized. BootID=", g_eaBootId,
         " Protocol=", BRIDGE_PROTOCOL_VER,
         " TradeMode=", TradeModeString(AccountInfoInteger(ACCOUNT_TRADE_MODE)),
         " ExecutionEnabled=", InpExecutionEnabled ? "true" : "false",
         " BridgeSecretLoaded=", g_bridgeSecretLoaded ? "true" : "false",
         " EmergencyStop=", g_emergencyStop ? "true" : "false",
         " UncertainQuarantine=", g_uncertainQuarantine ? "true" : "false",
         " StorageFailClosed=", g_storageFailClosed ? "true" : "false");
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   if(!g_storageFailClosed)
      PersistOwnedPositions();
   ReleaseSingleInstanceLock();
}

void OnTimer()
{
   if(!VerifySingleInstanceStillOwned())
   {
      TripStorageFailClosed("single_instance_mutex_ownership_lost");
      WriteHeartbeat();
      return;
   }
   CheckAccountIdentityContinuity();
   CheckEmergencyStopFailClosed();
   if(!g_bridgeSecretLoaded || g_sharedSecret == "")
      LoadBridgeSecret();

   string found = "";
   long search = FileFindFirst(InpBridgeSubdir + "\\inbox\\*.cmd.txt", found);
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
//| Broker-Evidence Transaction Classifier (NO g_inAiMutation flag!) |
//+------------------------------------------------------------------+
void OnTradeTransaction(
   const MqlTradeTransaction &trans,
   const MqlTradeRequest &request,
   const MqlTradeResult &result
)
{
   string dealReason = "NONE";
   string dealEntry  = "NONE";
   ulong  dealPosId  = 0;
   long   dealMagic  = 0;
   ulong  livePt     = 0;
   ulong  livePid    = trans.position;

   if(trans.deal > 0)
   {
      HistorySelect(TimeCurrent() - 86400, TimeCurrent() + 120);
      if(HistoryDealSelect(trans.deal))
      {
         dealReason = DealReasonString(HistoryDealGetInteger(trans.deal, DEAL_REASON));
         dealEntry  = DealEntryString(HistoryDealGetInteger(trans.deal, DEAL_ENTRY));
         dealPosId  = (ulong)HistoryDealGetInteger(trans.deal, DEAL_POSITION_ID);
         dealMagic  = HistoryDealGetInteger(trans.deal, DEAL_MAGIC);
         if(dealPosId > 0) livePid = dealPosId;
      }
   }

   if(livePid > 0)
   {
      ulong foundPt = 0, foundPid = 0;
      if(ResolveLivePositionByIdentifier(livePid, foundPt, foundPid))
      {
         livePt  = foundPt;
         livePid = foundPid;
      }
      else if(PositionSelectByTicket(trans.position))
      {
         livePt  = (ulong)PositionGetInteger(POSITION_TICKET);
         livePid = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
      }
   }

   bool correlatedAi = IsCorrelatedAiOrderOrDeal(trans.order, trans.deal);
   string classification = "OBSERVED";
   int idx = FindOwnedPositionIndex(livePid > 0 ? livePid : trans.position);

   if(idx >= 0)
   {
      if(trans.type == TRADE_TRANSACTION_DEAL_ADD && trans.deal > 0)
      {
         if(dealReason == "CLIENT" || dealReason == "MOBILE" || dealReason == "WEB")
         {
            g_ownedPositions[idx].takeover_flag = 1;
            ConsumeSignalDurable(g_ownedPositions[idx].signal_id);
            PersistOwnedPositions();
            classification = "MANUAL_DEAL_INTERVENTION";
         }
         else if(dealReason == "SL" || dealReason == "TP" || dealReason == "SO")
         {
            classification = "BROKER_" + dealReason + "_EXIT";
         }
         else if(dealReason == "EXPERT" && (correlatedAi || dealMagic == InpStrategyMagic))
         {
            classification = "AI_CORRELATED_DEAL";
         }
         else
         {
            g_ownedPositions[idx].takeover_flag = 1;
            ConsumeSignalDurable(g_ownedPositions[idx].signal_id);
            PersistOwnedPositions();
            classification = "UNCORRELATED_DEAL_TAKEOVER";
         }
      }
      else if(trans.type == TRADE_TRANSACTION_POSITION)
      {
         bool matchesExpectedAi =
            (MathAbs(trans.price_sl - g_ownedPositions[idx].last_ai_sl) <= _Point * 2.0 &&
             MathAbs(trans.price_tp - g_ownedPositions[idx].last_ai_tp) <= _Point * 2.0 &&
             (trans.volume <= 0.0 || MathAbs(trans.volume - g_ownedPositions[idx].last_ai_vol) <= 1e-5))
            ||
            (g_expectedMutActive &&
             (livePid == g_expectedMutPosId || livePt == g_expectedMutPosTicket) &&
             MathAbs(trans.price_sl - g_expectedMutSl) <= _Point * 2.0 &&
             MathAbs(trans.price_tp - g_expectedMutTp) <= _Point * 2.0);

         if(matchesExpectedAi)
         {
            classification = "AI_VERIFIED_POSITION_STATE";
         }
         else
         {
            g_ownedPositions[idx].takeover_flag = 1;
            ConsumeSignalDurable(g_ownedPositions[idx].signal_id);
            PersistOwnedPositions();
            classification = "MANUAL_POSITION_MODIFICATION";
         }
      }
   }

   g_txSequence++;
   string json = "{";
   json += "\"protocol_version\":\"" + BRIDGE_PROTOCOL_VER + "\",";
   json += "\"event_type\":\"trade_transaction\",";
   json += "\"event_utc\":\"" + IsoUtcNow() + "\",";
   json += "\"tx_type\":" + IntegerToString((int)trans.type) + ",";
   json += "\"order_ticket\":" + IntegerToString((long)trans.order) + ",";
   json += "\"deal_ticket\":" + IntegerToString((long)trans.deal) + ",";
   json += "\"position_ticket\":" + (livePt > 0 ? IntegerToString((long)livePt) : "null") + ",";
   json += "\"position_identifier\":" + (livePid > 0 ? IntegerToString((long)livePid) : "null") + ",";
   json += "\"deal_position_id\":" + (dealPosId > 0 ? IntegerToString((long)dealPosId) : "null") + ",";
   json += "\"deal_reason\":\"" + dealReason + "\",";
   json += "\"deal_entry\":\"" + dealEntry + "\",";
   json += "\"correlated_ai_order\":" + (correlatedAi ? "true" : "false") + ",";
   json += "\"classification\":\"" + classification + "\",";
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
