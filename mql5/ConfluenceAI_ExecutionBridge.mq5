//+------------------------------------------------------------------+
//|                               ConfluenceAI_ExecutionBridge.mq5   |
//|              CONFLUENCE AI V1.8.1 — Hardened Demo Bridge EA      |
//|                                          Apache-2.0 Open Source  |
//+------------------------------------------------------------------+
//| V1.8.1 HARDENED EXECUTION BOUNDARY INVARIANTS:                   |
//| 1. DURABLE DUPLICATE & IN-FLIGHT RECONCILIATION: Persists every  |
//|    command_id + intent_id to state/processed_intents.log and     |
//|    tracks state/inflight_intent.txt across terminal restarts.    |
//| 2. EA-SIDE SIGNED GRANT ENFORCEMENT: Verifies HMAC-SHA256 signed |
//|    state/active_grant.txt (account, session, symbol, actions,    |
//|    expiry, max_positions, durable max_entries) on every command. |
//| 3. FULL-FIELD HMAC-SHA256 & STRICT PARSER: Authenticates ALL 20  |
//|    command fields incl. max_deviation_points & comment; rejects  |
//|    wrong protocol_version, duplicate keys, malformed/future msgs.|
//| 4. DURABLE OWNERSHIP, NETTING GUARD & MANUAL PRECEDENCE IN EA:   |
//|    Tracks state/ea_positions.tsv + state/consumed_signals.log;   |
//|    blocks netting collisions & manual-takeover outstanding cmds. |
//| 5. INDEPENDENT TICKET RECONCILIATION & HONEST UNKNOWN VALUES:    |
//|    Resolves DEAL_POSITION_ID separately from ResultOrder();      |
//|    emits real pending_orders, deals, commission/swap or null.    |
//| 6. FAIL-CLOSED RESTART-SAFE EMERGENCY STOP & ACCOUNT SWITCHING:  |
//|    Continuous OnTimer account monitor + fail-closed estop file.  |
//+------------------------------------------------------------------+
#property copyright "CONFLUENCE AI — Ivan Lee Dorillo"
#property link      "https://github.com/ivanleedorillo-ops/CONFLUENCE-AI"
#property version   "1.81"
#property strict

#include <Trade\Trade.mqh>

#define BRIDGE_PROTOCOL_VER "confluence-mt5-bridge-v1.8.1"

//--- Operator-configured inputs (no passwords, no sockets, zero DLL imports)
input string   InpBridgeSubdir       = "ConfluenceAI"; // Subfolder inside MQL5/Files
input string   InpAuthorizedSymbol   = "XAUUSD";       // Exact single authorized symbol
input long     InpStrategyMagic      = 180001;         // Dedicated CONFLUENCE AI magic number
input int      InpPollMilliseconds   = 500;            // Local file IPC polling interval
input int      InpHeartbeatSeconds   = 2;              // Heartbeat write cadence
input int      InpMaxDeviationPoints = 20;             // Default max slippage deviation in points
input bool     InpExecutionEnabled   = false;          // Safe default: DISABLED until explicitly enabled

//--- Durable AI Position Ownership record inside EA
struct EaOwnedPosition
{
   ulong  position_ticket;
   string symbol;
   long   magic;
   string intent_id;
   string signal_id;
   double last_ai_vol;
   double last_ai_sl;
   double last_ai_tp;
   int    takeover_flag;
};

//--- Global state
CTrade           g_trade;
string           g_sharedSecret          = "";
string           g_terminalIdentity      = "";
string           g_accountFp             = "";
long             g_lastLogin             = -1;
string           g_lastServer            = "";
long             g_lastTradeMode         = -1;
datetime         g_lastHeartbeat         = 0;
long             g_heartbeatSeq          = 0;
string           g_activeSessionId       = "";
string           g_activeGrantId         = "";
bool             g_emergencyStop         = false;
bool             g_uncertainQuarantine   = false;
bool             g_inAiMutation          = false;
int              g_txSequence            = 0;
string           g_processedCommandIds[];
string           g_processedIntentIds[];
string           g_consumedSignalIds[];
EaOwnedPosition  g_ownedPositions[];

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
//| File I/O Helpers                                                 |
//+------------------------------------------------------------------+
string ReadSmallFile(const string relPath, bool &fileOpened)
{
   fileOpened = false;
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

bool WriteTextFile(const string relPath, const string body)
{
   int handle = FileOpen(relPath, FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(handle == INVALID_HANDLE)
      return false;
   FileWriteString(handle, body);
   FileClose(handle);
   return true;
}

bool AppendLineFile(const string relPath, const string line)
{
   int handle = FileOpen(relPath, FILE_READ | FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(handle == INVALID_HANDLE)
      return false;
   FileSeek(handle, 0, SEEK_END);
   FileWriteString(handle, line + "\n");
   FileClose(handle);
   return true;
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
      if(eq <= 0) return false; // Malformed line
      string k = StringSubstr(line, 0, eq);
      string v = StringSubstr(line, eq + 1);
      StringTrimLeft(k);
      StringTrimRight(k);
      if(k == "") return false;
      // Reject duplicate/ambiguous keys!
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
//| Durable Restart-Safe Duplicate, Signal & Ownership Persistence   |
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
         if(StringSplit(lines[i], '\t', cols) >= 9)
         {
            int idx = ArraySize(g_ownedPositions);
            ArrayResize(g_ownedPositions, idx + 1);
            g_ownedPositions[idx].position_ticket = (ulong)StringToInteger(cols[0]);
            g_ownedPositions[idx].symbol          = cols[1];
            g_ownedPositions[idx].magic           = StringToInteger(cols[2]);
            g_ownedPositions[idx].intent_id       = cols[3];
            g_ownedPositions[idx].signal_id       = cols[4];
            g_ownedPositions[idx].last_ai_vol     = StringToDouble(cols[5]);
            g_ownedPositions[idx].last_ai_sl      = StringToDouble(cols[6]);
            g_ownedPositions[idx].last_ai_tp      = StringToDouble(cols[7]);
            g_ownedPositions[idx].takeover_flag   = (int)StringToInteger(cols[8]);
         }
      }
   }

   // Detect crashed in-flight execution across terminal restart -> FAIL-CLOSED QUARANTINE!
   string inflight = ReadSmallFile(InpBridgeSubdir + "\\state\\inflight_intent.txt", opened);
   if(opened && StringLen(inflight) > 0)
   {
      g_uncertainQuarantine = true;
      Print("CONFLUENCE AI V1.8.1 FAIL-CLOSED: Unresolved inflight intent detected on restart: ", inflight);
   }
}

void PersistOwnedPositions()
{
   string body = "";
   int n = ArraySize(g_ownedPositions);
   for(int i = 0; i < n; i++)
   {
      body += StringFormat("%I64u\t%s\t%I64d\t%s\t%s\t%.6f\t%.6f\t%.6f\t%d\n",
                           g_ownedPositions[i].position_ticket,
                           g_ownedPositions[i].symbol,
                           g_ownedPositions[i].magic,
                           g_ownedPositions[i].intent_id,
                           g_ownedPositions[i].signal_id,
                           g_ownedPositions[i].last_ai_vol,
                           g_ownedPositions[i].last_ai_sl,
                           g_ownedPositions[i].last_ai_tp,
                           g_ownedPositions[i].takeover_flag);
   }
   WriteTextFile(InpBridgeSubdir + "\\state\\ea_positions.tsv", body);
}

int FindOwnedPositionIndex(const ulong posTicket)
{
   int n = ArraySize(g_ownedPositions);
   for(int i = 0; i < n; i++)
      if(g_ownedPositions[i].position_ticket == posTicket)
         return i;
   return -1;
}

void RecordProcessedDurable(const string cmdId, const string intentId, const string status)
{
   if(cmdId != "" && !ArrayContainsStr(g_processedCommandIds, cmdId))
      ArrayAppendStr(g_processedCommandIds, cmdId);
   if(intentId != "" && !ArrayContainsStr(g_processedIntentIds, intentId))
      ArrayAppendStr(g_processedIntentIds, intentId);
   AppendLineFile(InpBridgeSubdir + "\\state\\processed_intents.log",
                  cmdId + "\t" + intentId + "\t" + status + "\t" + IsoUtcNow());
}

void ConsumeSignalDurable(const string sigId)
{
   if(sigId == "" || ArrayContainsStr(g_consumedSignalIds, sigId))
      return;
   ArrayAppendStr(g_consumedSignalIds, sigId);
   AppendLineFile(InpBridgeSubdir + "\\state\\consumed_signals.log", sigId);
}

int ReadGrantEntriesUsed(const string grantId)
{
   bool opened = false;
   string raw = ReadSmallFile(InpBridgeSubdir + "\\state\\grant_usage_" + grantId + ".txt", opened);
   if(!opened) return 0;
   return (int)StringToInteger(raw);
}

void IncrementGrantEntriesUsed(const string grantId)
{
   int next = ReadGrantEntriesUsed(grantId) + 1;
   WriteTextFile(InpBridgeSubdir + "\\state\\grant_usage_" + grantId + ".txt", IntegerToString(next));
}

//+------------------------------------------------------------------+
//| Fail-Closed Emergency Stop & Bridge Secret Helpers               |
//+------------------------------------------------------------------+
bool LoadBridgeSecret()
{
   bool opened = false;
   string raw = ReadSmallFile(InpBridgeSubdir + "\\bridge.key", opened);
   StringTrimLeft(raw);
   StringTrimRight(raw);
   if(!opened || StringLen(raw) < 32)
      return false;
   g_sharedSecret = raw;
   return true;
}

bool CheckEmergencyStopFailClosed()
{
   if(g_emergencyStop) return true;
   string flagPath = InpBridgeSubdir + "\\state\\emergency_stop.json";
   if(!FileIsExist(flagPath))
      return false;
   bool opened = false;
   string raw = ReadSmallFile(flagPath, opened);
   // FAIL-CLOSED: if emergency_stop.json exists but cannot be read or is malformed, halt!
   if(!opened || StringLen(raw) == 0)
   {
      g_emergencyStop = true;
      return true;
   }
   if(StringFind(raw, "\"emergency_stop_active\": true") >= 0 ||
      StringFind(raw, "\"emergency_stop_active\":true") >= 0)
   {
      g_emergencyStop = true;
      return true;
   }
   if(StringFind(raw, "\"emergency_stop_active\"") < 0)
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
   WriteTextFile(InpBridgeSubdir + "\\state\\emergency_stop.json", body);
}

//+------------------------------------------------------------------+
//| EA-Side Active Signed Grant Verification (Phase A Item 2)        |
//+------------------------------------------------------------------+
bool ValidateActiveSignedGrant(
   const string reqGrantId,
   const string reqSessionId,
   const string reqAction,
   const string reqSymbol,
   const string currentFp,
   string &failReason
)
{
   failReason = "";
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
   string acctFp    = LookupField(k, v, "account_fingerprint", f);
   string termId    = LookupField(k, v, "terminal_identity", f);
   string authSym   = LookupField(k, v, "authorized_symbol", f);
   string stratVer  = LookupField(k, v, "strategy_version", f);
   string stratFp   = LookupField(k, v, "strategy_fingerprint", f);
   string riskFp    = LookupField(k, v, "risk_config_fingerprint", f);
   int    maxPos    = (int)StringToInteger(LookupField(k, v, "max_positions", f));
   int    maxEnt    = (int)StringToInteger(LookupField(k, v, "max_entries", f));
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
      "|account_fingerprint=" + acctFp +
      "|terminal_identity=" + termId +
      "|authorized_symbol=" + authSym +
      "|strategy_version=" + stratVer +
      "|strategy_fingerprint=" + stratFp +
      "|risk_config_fingerprint=" + riskFp +
      "|max_positions=" + IntegerToString(maxPos) +
      "|max_entries=" + IntegerToString(maxEnt) +
      "|permitted_actions_csv=" + actsCsv +
      "|status=" + status +
      "|issued_at_utc=" + issued +
      "|expires_at_utc=" + expires;

   if(g_sharedSecret == "" || HmacSha256Hex(g_sharedSecret, canonical) != sig)
   {
      failReason = "Active grant HMAC-SHA256 verification failed";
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
      int used = ReadGrantEntriesUsed(grantId);
      if(used >= maxEnt)
      {
         failReason = "Grant max_entries limit reached at EA boundary";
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
//| Independent Ticket & Deal Reconciliation (Phase A Items 6 & 7)   |
//+------------------------------------------------------------------+
bool ResolveDealDetails(
   const ulong dealTicket,
   ulong &outPositionId,
   double &outCommission,
   double &outSwap,
   double &outFee,
   bool &outHasFinancials
)
{
   outPositionId = 0;
   outCommission = 0.0;
   outSwap = 0.0;
   outFee = 0.0;
   outHasFinancials = false;
   if(dealTicket == 0)
      return false;
   HistorySelect(TimeCurrent() - 86400, TimeCurrent() + 120);
   if(!HistoryDealSelect(dealTicket))
      return false;
   outPositionId = (ulong)HistoryDealGetInteger(dealTicket, DEAL_POSITION_ID);
   outCommission = HistoryDealGetDouble(dealTicket, DEAL_COMMISSION);
   outSwap       = HistoryDealGetDouble(dealTicket, DEAL_SWAP);
   outFee        = HistoryDealGetDouble(dealTicket, DEAL_FEE);
   outHasFinancials = true;
   return true;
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

   WriteTextFile(InpBridgeSubdir + "\\outbox\\" + cmdId + ".ack.json", json);
}

//+------------------------------------------------------------------+
//| Publish state/heartbeat.json (positions, pending orders, deals)  |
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

   // 1. Open positions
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
      posJson += "\"position_ticket\":" + IntegerToString((long)posId) + ",";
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

   // 2. Actual pending orders (Phase A Item 7)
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

   // 3. Recent broker deal history (last 20 deals within 24h)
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
         dealJson += "{";
         dealJson += "\"deal_ticket\":" + IntegerToString((long)dTicket) + ",";
         dealJson += "\"order_ticket\":" + IntegerToString((long)HistoryDealGetInteger(dTicket, DEAL_ORDER)) + ",";
         dealJson += "\"position_ticket\":" + IntegerToString((long)HistoryDealGetInteger(dTicket, DEAL_POSITION_ID)) + ",";
         dealJson += "\"symbol\":\"" + JsonEscape(HistoryDealGetString(dTicket, DEAL_SYMBOL)) + "\",";
         dealJson += "\"deal_reason\":\"" + DealReasonString(HistoryDealGetInteger(dTicket, DEAL_REASON)) + "\",";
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
   json += "\"ea_version\":\"1.8.1\",";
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
   json += "\"open_positions\":" + posJson + ",";
   json += "\"pending_orders\":" + ordJson + ",";
   json += "\"recent_deals\":" + dealJson + ",";
   json += "\"emergency_stop_active\":" + (g_emergencyStop ? "true" : "false") + ",";
   json += "\"uncertain_quarantine_active\":" + (g_uncertainQuarantine ? "true" : "false");
   json += "}";

   WriteTextFile(InpBridgeSubdir + "\\state\\heartbeat.json", json);
   g_lastHeartbeat = TimeGMT();
}

//+------------------------------------------------------------------+
//| Continuous Account-Switch Monitor inside EA (Phase A Item 10)    |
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
   string relPath = InpBridgeSubdir + "\\inbox\\" + fileName;
   bool opened = false;
   string body = ReadSmallFile(relPath, opened);
   FileDelete(relPath); // Consume atomically
   if(!opened || body == "")
      return;

   string k[], v[];
   if(!ParseStrictKeyValue(body, k, v))
   {
      WriteAck(fileName, "", "malformed_rejected", -101, "Malformed or duplicate-key command file rejected",
               0, 0, 0, 0, 0, 0, 0, 0, false, 0, 0, 0);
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
   int    devPts  = (int)StringToInteger(LookupField(k, v, "max_deviation_points", f));
   string comment = LookupField(k, v, "comment", f);
   string issued  = LookupField(k, v, "issued_at_utc", f);
   string expires = LookupField(k, v, "expires_at_utc", f);
   string sig     = LookupField(k, v, "hmac_sha256", f);

   if(cmdId == "" || intent == "" || ContainsForbiddenChars(cmdId) || ContainsForbiddenChars(comment))
   {
      WriteAck(cmdId != "" ? cmdId : fileName, intent, "malformed_rejected", -102,
               "Missing required identifiers or forbidden characters in command",
               0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   if(proto != BRIDGE_PROTOCOL_VER)
   {
      WriteAck(cmdId, intent, "protocol_rejected", -103, "Protocol version mismatch",
               0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   // Durable duplicate check across restarts (command_id AND intent_id!)
   if(ArrayContainsStr(g_processedCommandIds, cmdId) || ArrayContainsStr(g_processedIntentIds, intent))
   {
      WriteAck(cmdId, intent, "duplicate_rejected", -1, "Duplicate command_id or intent_id rejected (durable)",
               0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   // Emergency stop command always honored & persisted durably
   if(action == "emergency_stop")
   {
      PersistEmergencyStopFlag("command_emergency_stop:" + cmdId);
      RecordProcessedDurable(cmdId, intent, "emergency_acknowledged");
      WriteAck(cmdId, intent, "emergency_acknowledged", 0, "Emergency stop persisted in EA",
               0, 0, 0, 0, 0, 0, 0, 0, false, 0, 0, 0);
      WriteHeartbeat();
      return;
   }

   // Gate 1: Full-field HMAC-SHA256 authentication (all 20 execution fields!)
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
      "|max_deviation_points=" + IntegerToString(devPts) +
      "|comment=" + comment +
      "|issued_at_utc=" + issued +
      "|expires_at_utc=" + expires;

   if(g_sharedSecret == "" || HmacSha256Hex(g_sharedSecret, canonical) != sig)
   {
      RecordProcessedDurable(cmdId, intent, "auth_rejected");
      WriteAck(cmdId, intent, "auth_rejected", -2, "Full-field HMAC-SHA256 authentication failed",
               0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   // Gate 2: Timestamp & expiration check (reject expired, invalid, or future-dated commands)
   datetime issTs = ParseIsoUtc(issued);
   datetime expTs = ParseIsoUtc(expires);
   datetime nowGmt = TimeGMT();
   if(issTs == 0 || expTs == 0 || expTs <= issTs || issTs > nowGmt + 30 || nowGmt >= expTs)
   {
      RecordProcessedDurable(cmdId, intent, "expired_rejected");
      WriteAck(cmdId, intent, "expired_rejected", -14, "Command expired or invalid timestamp window",
               0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   // Gate 3: Authoritative DEMO account verification immediately before mutation
   long actualTradeMode = AccountInfoInteger(ACCOUNT_TRADE_MODE);
   if(actualTradeMode != ACCOUNT_TRADE_MODE_DEMO || expMode != "DEMO")
   {
      RecordProcessedDurable(cmdId, intent, "account_mode_rejected");
      WriteAck(cmdId, intent, "account_mode_rejected", -3, "BLOCKED: Connected MT5 account is NOT DEMO",
               0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   string currentFp = ComputeCurrentAccountFingerprint();
   if(currentFp != expFp)
   {
      RecordProcessedDurable(cmdId, intent, "account_mode_rejected");
      WriteAck(cmdId, intent, "account_mode_rejected", -4, "BLOCKED: Account fingerprint mismatch",
               0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   // Gate 4: Fail-closed emergency stop, uncertain quarantine, and InpExecutionEnabled check
   if(!InpExecutionEnabled || g_uncertainQuarantine || CheckEmergencyStopFailClosed())
   {
      RecordProcessedDurable(cmdId, intent, "rejected");
      WriteAck(cmdId, intent, "rejected", -5, "Execution disabled, uncertain quarantine, or emergency stop active in EA",
               0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   // Gate 5: Exact symbol & magic match + EA-side active signed grant verification
   if(symbol != InpAuthorizedSymbol || magic != InpStrategyMagic || devPts < 1 || devPts > 200)
   {
      RecordProcessedDurable(cmdId, intent, "rejected");
      WriteAck(cmdId, intent, "rejected", -6, "Symbol, magic number, or max_deviation_points invalid",
               0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   string grantErr = "";
   if(!ValidateActiveSignedGrant(grantId, sessId, action, symbol, currentFp, grantErr))
   {
      RecordProcessedDurable(cmdId, intent, "grant_rejected");
      WriteAck(cmdId, intent, "grant_rejected", -15, "EA grant check failed: " + grantErr,
               0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   // Gate 6: Netting collision, consumed signal, durable ownership & manual takeover check inside EA
   if(action == "market_buy" || action == "market_sell")
   {
      if(vol <= 0.0 || sl <= 0.0)
      {
         RecordProcessedDurable(cmdId, intent, "rejected");
         WriteAck(cmdId, intent, "rejected", -7, "Market entry requires positive volume and mandatory protective SL",
                  0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
      if(sigId != "" && ArrayContainsStr(g_consumedSignalIds, sigId))
      {
         RecordProcessedDurable(cmdId, intent, "manual_takeover_rejected");
         WriteAck(cmdId, intent, "manual_takeover_rejected", -16, "Signal already consumed or manually closed",
                  0, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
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
                           0, 0, pid, 0, 0, vol, sl, tp, false, 0, 0, 0);
                  return;
               }
            }
         }
      }
   }
   else if(action == "modify_sl" || action == "modify_tp" || action == "close_position" || action == "partial_close")
   {
      if(ticket == 0 || !PositionSelectByTicket(ticket))
      {
         RecordProcessedDurable(cmdId, intent, "rejected");
         WriteAck(cmdId, intent, "rejected", -8, "Position ticket not found",
                  0, 0, ticket, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
      ulong pid = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
      int idx = FindOwnedPositionIndex(pid);
      if(PositionGetString(POSITION_SYMBOL) != symbol || PositionGetInteger(POSITION_MAGIC) != InpStrategyMagic || idx < 0)
      {
         RecordProcessedDurable(cmdId, intent, "manual_takeover_rejected");
         WriteAck(cmdId, intent, "manual_takeover_rejected", -18, "Position is unmanaged or not in durable EA ownership",
                  0, 0, pid, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
      // Check if human intervened externally while command was queued!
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
                  0, 0, pid, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
   }

   // Write durable in-flight marker BEFORE sending to broker (restart-safe crash recovery!)
   WriteTextFile(InpBridgeSubdir + "\\state\\inflight_intent.txt", cmdId + "\t" + intent + "\t" + action + "\t" + IsoUtcNow());

   g_trade.SetExpertMagicNumber(InpStrategyMagic);
   g_trade.SetDeviationInPoints(devPts);
   g_inAiMutation = true;

   bool ok = false;
   if(action == "market_buy")
      ok = g_trade.Buy(vol, symbol, 0.0, sl, tp, comment);
   else if(action == "market_sell")
      ok = g_trade.Sell(vol, symbol, 0.0, sl, tp, comment);
   else if(action == "modify_sl" || action == "modify_tp")
   {
      double newSl = (action == "modify_sl") ? sl : PositionGetDouble(POSITION_SL);
      double newTp = (action == "modify_tp") ? tp : PositionGetDouble(POSITION_TP);
      if(newSl <= 0.0)
      {
         g_inAiMutation = false;
         FileDelete(InpBridgeSubdir + "\\state\\inflight_intent.txt");
         RecordProcessedDurable(cmdId, intent, "rejected");
         WriteAck(cmdId, intent, "rejected", -9, "Refused removing protective stop-loss",
                  0, 0, ticket, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
      ok = g_trade.PositionModify(ticket, newSl, newTp);
   }
   else if(action == "close_position")
      ok = g_trade.PositionClose(ticket);
   else if(action == "partial_close")
      ok = g_trade.PositionClosePartial(ticket, vol);
   else if(action == "cancel_pending")
   {
      if(ticket == 0 || !OrderSelect(ticket) || OrderGetInteger(ORDER_MAGIC) != InpStrategyMagic || OrderGetString(ORDER_SYMBOL) != symbol)
      {
         g_inAiMutation = false;
         FileDelete(InpBridgeSubdir + "\\state\\inflight_intent.txt");
         RecordProcessedDurable(cmdId, intent, "rejected");
         WriteAck(cmdId, intent, "rejected", -12, "Refused cancelling non-AI-owned pending order",
                  ticket, 0, 0, 0, 0, vol, sl, tp, false, 0, 0, 0);
         return;
      }
      ok = g_trade.OrderDelete(ticket);
   }
   else
   {
      g_inAiMutation = false;
      FileDelete(InpBridgeSubdir + "\\state\\inflight_intent.txt");
      RecordProcessedDurable(cmdId, intent, "rejected");
      WriteAck(cmdId, intent, "rejected", -13, "Unsupported action rejected explicitly",
               0, 0, ticket, 0, 0, vol, sl, tp, false, 0, 0, 0);
      return;
   }

   g_inAiMutation = false;
   FileDelete(InpBridgeSubdir + "\\state\\inflight_intent.txt");

   int   ret         = (int)g_trade.ResultRetcode();
   ulong orderTicket = g_trade.ResultOrder();
   ulong dealTicket  = g_trade.ResultDeal();
   double execPrice  = g_trade.ResultPrice();
   double execVol    = g_trade.ResultVolume();

   // Independent ticket & financial reconciliation (NEVER assume order_ticket == position_ticket!)
   ulong resolvedPosId = (action == "modify_sl" || action == "modify_tp" || action == "close_position" || action == "partial_close") ? ticket : 0;
   double comm = 0.0, swp = 0.0, fee = 0.0;
   bool hasFin = false;
   if(dealTicket > 0)
   {
      ulong dealPosId = 0;
      if(ResolveDealDetails(dealTicket, dealPosId, comm, swp, fee, hasFin) && dealPosId > 0)
         resolvedPosId = dealPosId;
   }

   string status = "rejected";
   if(ret == TRADE_RETCODE_TIMEOUT || ret == TRADE_RETCODE_CONNECTION || !TerminalInfoInteger(TERMINAL_CONNECTED))
   {
      status = "uncertain_outcome";
      g_uncertainQuarantine = true;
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
      else if(resolvedPosId == 0)
      {
         // Fill retcode without resolvable DEAL_POSITION_ID -> uncertain until reconciled!
         status = "uncertain_outcome";
         g_uncertainQuarantine = true;
      }
      else
         status = (execVol > 0.0 && execVol < vol - 1e-6) ? "partial_fill" : "filled";
   }

   // Persist durable AI ownership & grant entry count updates
   if((status == "filled" || status == "partial_fill") && resolvedPosId > 0)
   {
      IncrementGrantEntriesUsed(grantId);
      ConsumeSignalDurable(sigId);
      int idx = FindOwnedPositionIndex(resolvedPosId);
      if(idx < 0)
      {
         idx = ArraySize(g_ownedPositions);
         ArrayResize(g_ownedPositions, idx + 1);
      }
      g_ownedPositions[idx].position_ticket = resolvedPosId;
      g_ownedPositions[idx].symbol          = symbol;
      g_ownedPositions[idx].magic           = InpStrategyMagic;
      g_ownedPositions[idx].intent_id       = intent;
      g_ownedPositions[idx].signal_id       = sigId;
      g_ownedPositions[idx].last_ai_vol     = execVol > 0.0 ? execVol : vol;
      g_ownedPositions[idx].last_ai_sl      = sl;
      g_ownedPositions[idx].last_ai_tp      = tp;
      g_ownedPositions[idx].takeover_flag   = 0;
      PersistOwnedPositions();
   }
   else if(status == "modified" && resolvedPosId > 0)
   {
      int idx = FindOwnedPositionIndex(resolvedPosId);
      if(idx >= 0)
      {
         if(action == "modify_sl") g_ownedPositions[idx].last_ai_sl = sl;
         if(action == "modify_tp") g_ownedPositions[idx].last_ai_tp = tp;
         PersistOwnedPositions();
      }
   }
   else if(status == "closed" && resolvedPosId > 0)
   {
      int idx = FindOwnedPositionIndex(resolvedPosId);
      if(idx >= 0)
      {
         if(action == "partial_close" && PositionSelectByTicket(resolvedPosId))
            g_ownedPositions[idx].last_ai_vol = PositionGetDouble(POSITION_VOLUME);
         else
            g_ownedPositions[idx].last_ai_vol = 0.0;
         PersistOwnedPositions();
      }
   }

   RecordProcessedDurable(cmdId, intent, status);
   WriteAck(cmdId, intent, status, ret, g_trade.ResultRetcodeDescription(),
            orderTicket, dealTicket, resolvedPosId, execPrice, execVol, vol, sl, tp,
            hasFin, comm, swp, fee);
   WriteHeartbeat();
}

//+------------------------------------------------------------------+
//| Expert Lifecycle                                                 |
//+------------------------------------------------------------------+
int OnInit()
{
   g_terminalIdentity = TerminalInfoString(TERMINAL_DATA_PATH);
   LoadBridgeSecret();
   LoadDurableState();
   CheckEmergencyStopFailClosed();
   CheckAccountIdentityContinuity();
   EventSetMillisecondTimer(MathMax(250, InpPollMilliseconds));
   WriteHeartbeat();
   Print("CONFLUENCE AI V1.8.1 Bridge initialized. TradeMode=", TradeModeString(AccountInfoInteger(ACCOUNT_TRADE_MODE)),
         " ExecutionEnabled=", InpExecutionEnabled ? "true" : "false",
         " EmergencyStop=", g_emergencyStop ? "true" : "false",
         " UncertainQuarantine=", g_uncertainQuarantine ? "true" : "false");
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   PersistOwnedPositions();
}

void OnTimer()
{
   CheckAccountIdentityContinuity();
   CheckEmergencyStopFailClosed();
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

void OnTradeTransaction(
   const MqlTradeTransaction &trans,
   const MqlTradeRequest &request,
   const MqlTradeResult &result
)
{
   // If an AI-owned position changed outside g_inAiMutation -> human intervention takeover!
   if(!g_inAiMutation && trans.position > 0)
   {
      int idx = FindOwnedPositionIndex(trans.position);
      if(idx >= 0)
      {
         g_ownedPositions[idx].takeover_flag = 1;
         ConsumeSignalDurable(g_ownedPositions[idx].signal_id);
         PersistOwnedPositions();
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
   json += "\"position_ticket\":" + IntegerToString((long)trans.position) + ",";
   json += "\"symbol\":\"" + JsonEscape(trans.symbol) + "\",";
   json += "\"price\":" + DoubleToString(trans.price, _Digits) + ",";
   json += "\"stop_loss\":" + DoubleToString(trans.price_sl, _Digits) + ",";
   json += "\"take_profit\":" + DoubleToString(trans.price_tp, _Digits) + ",";
   json += "\"volume\":" + DoubleToString(trans.volume, 4) + ",";
   json += "\"by_ai_mutation\":" + (g_inAiMutation ? "true" : "false") + ",";
   json += "\"account_trade_mode\":\"" + TradeModeString(AccountInfoInteger(ACCOUNT_TRADE_MODE)) + "\",";
   json += "\"account_fingerprint\":\"" + ComputeCurrentAccountFingerprint() + "\"";
   json += "}";

   string fname = StringFormat("%s\\transactions\\tx_%I64d_%d.json", InpBridgeSubdir, (long)TimeGMT(), g_txSequence);
   WriteTextFile(fname, json);
   WriteHeartbeat();
}
//+------------------------------------------------------------------+
