// 윈도우 PC를 아이패드 버튼판에 붙이는 부분. deck.ps1이 윈도우에 원래 있는 .NET으로 읽어서 씀 (C# 5까지만 씀).
// 이 PC가 리눅스 버튼판에 먼저 말을 걸고, 여기로 들어오는 문은 안 엶. 받는 명령은 아래 Act()에 있는 것뿐임.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using Microsoft.Win32;

namespace IpadDeck
{
    public class DeckError : Exception { public DeckError(string m) : base(m) { } }

    // ------------------------------------------------------------ JSON
    public static class Json
    {
        public static string Write(object v) { StringBuilder b = new StringBuilder(); Put(b, v); return b.ToString(); }

        static void Put(StringBuilder b, object v)
        {
            if (v == null) { b.Append("null"); return; }
            if (v is bool) { b.Append((bool)v ? "true" : "false"); return; }
            string s = v as string;
            if (s != null)
            {
                b.Append('"');
                foreach (char c in s)
                    if (c == '"' || c == '\\') b.Append('\\').Append(c);
                    else if (c < 32 || c > 126) b.Append("\\u").Append(((int)c).ToString("x4"));
                    else b.Append(c);
                b.Append('"'); return;
            }
            Dictionary<string, object> d = v as Dictionary<string, object>;
            if (d != null)
            {
                b.Append('{'); bool first = true;
                foreach (KeyValuePair<string, object> p in d) { if (!first) b.Append(','); first = false; Put(b, p.Key); b.Append(':'); Put(b, p.Value); }
                b.Append('}'); return;
            }
            List<object> l = v as List<object>;
            if (l != null)
            {
                b.Append('['); for (int i = 0; i < l.Count; i++) { if (i > 0) b.Append(','); Put(b, l[i]); }
                b.Append(']'); return;
            }
            b.Append(Convert.ToDouble(v, CultureInfo.InvariantCulture).ToString("0.###", CultureInfo.InvariantCulture));
        }

        public static object Read(string s)
        {
            int i = 0; object v = Get(s, ref i, 0); Skip(s, ref i);
            if (i != s.Length) throw new FormatException("json");
            return v;
        }

        static void Skip(string s, ref int i) { while (i < s.Length && (s[i] == ' ' || s[i] == '\n' || s[i] == '\r' || s[i] == '\t')) i++; }

        static object Get(string s, ref int i, int deep)
        {
            Skip(s, ref i);
            if (deep > 200 || i >= s.Length) throw new FormatException("json");
            char c = s[i];
            if (c == '{')
            {
                Dictionary<string, object> d = new Dictionary<string, object>(); i++; Skip(s, ref i);
                if (i < s.Length && s[i] == '}') { i++; return d; }
                while (true)
                {
                    Skip(s, ref i); if (i >= s.Length || s[i] != '"') throw new FormatException("json");
                    string k = Str(s, ref i); Skip(s, ref i);
                    if (i >= s.Length || s[i++] != ':') throw new FormatException("json");
                    d[k] = Get(s, ref i, deep + 1); Skip(s, ref i);
                    if (i >= s.Length) throw new FormatException("json");
                    char e = s[i++]; if (e == '}') return d; if (e != ',') throw new FormatException("json");
                }
            }
            if (c == '[')
            {
                List<object> l = new List<object>(); i++; Skip(s, ref i);
                if (i < s.Length && s[i] == ']') { i++; return l; }
                while (true)
                {
                    l.Add(Get(s, ref i, deep + 1)); Skip(s, ref i);
                    if (i >= s.Length) throw new FormatException("json");
                    char e = s[i++]; if (e == ']') return l; if (e != ',') throw new FormatException("json");
                }
            }
            if (c == '"') return Str(s, ref i);
            int a = i; while (i < s.Length && ",]} \n\r\t".IndexOf(s[i]) < 0) i++;
            string w = s.Substring(a, i - a);
            if (w == "null") return null; if (w == "true") return true; if (w == "false") return false;
            return double.Parse(w, NumberStyles.Float, CultureInfo.InvariantCulture);
        }

        static string Str(string s, ref int i)
        {
            StringBuilder b = new StringBuilder(); i++;
            while (true)
            {
                if (i >= s.Length) throw new FormatException("json");
                char c = s[i++];
                if (c == '"') return b.ToString();
                if (c != '\\') { b.Append(c); continue; }
                if (i >= s.Length) throw new FormatException("json");
                c = s[i++];
                if (c == 'u') { if (i + 4 > s.Length) throw new FormatException("json"); b.Append((char)Convert.ToInt32(s.Substring(i, 4), 16)); i += 4; }
                else b.Append(c == 'n' ? '\n' : c == 't' ? '\t' : c == 'r' ? '\r' : c == 'b' ? '\b' : c == 'f' ? '\f' : c);
            }
        }

        public static Dictionary<string, object> Map(params object[] kv)
        {
            Dictionary<string, object> d = new Dictionary<string, object>();
            for (int i = 0; i + 1 < kv.Length; i += 2) d[(string)kv[i]] = kv[i + 1];
            return d;
        }
        public static object At(object d, string k) { Dictionary<string, object> m = d as Dictionary<string, object>; object v; return m != null && m.TryGetValue(k, out v) ? v : null; }
        public static string S(object d, string k) { object v = At(d, k); return v == null ? "" : v is string ? (string)v : v is bool ? ((bool)v ? "true" : "false") : v is double ? ((double)v).ToString(CultureInfo.InvariantCulture) : ""; }
        public static double N(object d, string k) { object v = At(d, k); return v is double ? (double)v : 0; }
        public static bool B(object d, string k) { object v = At(d, k); return v is bool && (bool)v; }
    }

    // ------------------------------------------------------------ 버튼판과 주고받기. 양쪽 다 연결 키로 암호화하고 서명함
    public class Link
    {
        readonly string url; readonly string key; double offset;
        public Link(string host, int port, string key) { url = "http://" + host + ":" + port; this.key = key; }

        static string Hex(byte[] b) { StringBuilder s = new StringBuilder(b.Length * 2); foreach (byte x in b) s.Append(x.ToString("x2")); return s.ToString(); }
        static byte[] Hmac(string k, string m) { using (HMACSHA256 h = new HMACSHA256(Encoding.UTF8.GetBytes(k))) return h.ComputeHash(Encoding.UTF8.GetBytes(m)); }
        static string Sha(byte[] b) { using (SHA256 h = SHA256.Create()) return Hex(h.ComputeHash(b)); }
        static string Fresh(int n) { byte[] b = new byte[n]; using (RandomNumberGenerator r = RandomNumberGenerator.Create()) r.GetBytes(b); return Hex(b); }
        static double Now() { return (DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds; }
        static bool Same(string a, string b) { if (a.Length != b.Length) return false; int d = 0; for (int i = 0; i < a.Length; i++) d |= a[i] ^ b[i]; return d == 0; }

        static byte[] Mix(byte[] data, string ek, string n)
        {
            byte[] o = new byte[data.Length];
            for (int i = 0; i < data.Length; i += 32) { byte[] p = Hmac(ek, n + ":" + (i / 32)); for (int q = i; q < Math.Min(data.Length, i + 32); q++) o[q] = (byte)(data[q] ^ p[q - i]); }
            return o;
        }
        public static string Seal(string key, string way, string text)
        {
            string ek = Hex(Hmac(key, "ipad-deck " + way + "-enc")), mk = Hex(Hmac(key, "ipad-deck " + way + "-mac")), n = Fresh(16);
            string box = Hex(Mix(Encoding.UTF8.GetBytes(text), ek, n));
            return Json.Write(Json.Map("n", n, "box", box, "tag", Hex(Hmac(mk, n + ":" + box))));
        }
        public static string Open(string key, string way, string sealedText)
        {
            object d = Json.Read(sealedText);
            string ek = Hex(Hmac(key, "ipad-deck " + way + "-enc")), mk = Hex(Hmac(key, "ipad-deck " + way + "-mac")), n = Json.S(d, "n"), box = Json.S(d, "box");
            if (!Same(Hex(Hmac(mk, n + ":" + box)), Json.S(d, "tag"))) throw new DeckError("버튼판이 보낸 게 맞는지 확인이 안 돼");
            byte[] b = new byte[box.Length / 2]; for (int i = 0; i < b.Length; i++) b[i] = Convert.ToByte(box.Substring(i * 2, 2), 16);
            return Encoding.UTF8.GetString(Mix(b, ek, n));
        }

        public object Call(string path, Dictionary<string, object> d, int timeout) { return Call(path, d, timeout, true); }
        object Call(string path, Dictionary<string, object> d, int timeout, bool retry)
        {
            byte[] body = Encoding.UTF8.GetBytes(Seal(key, "pc-up", Json.Write(d)));
            string ts = Math.Round(Now() + offset).ToString(CultureInfo.InvariantCulture), nonce = Fresh(12);
            HttpWebRequest q = (HttpWebRequest)WebRequest.Create(url + path);
            q.Method = "POST"; q.Proxy = null; q.Timeout = timeout; q.ReadWriteTimeout = timeout; q.ContentType = "application/json"; q.ServicePoint.Expect100Continue = false; q.ServicePoint.ConnectionLimit = 8; q.AllowAutoRedirect = false;
            q.Headers["X-Deck-Time"] = ts; q.Headers["X-Deck-Nonce"] = nonce; q.Headers["X-Deck-Sig"] = Hex(Hmac(key, path + "\n" + ts + "\n" + nonce + "\n" + Sha(body)));
            string text;
            try
            {
                using (Stream o = q.GetRequestStream()) o.Write(body, 0, body.Length);
                using (WebResponse r = q.GetResponse()) text = Text(r);
            }
            catch (WebException e)
            {
                HttpWebResponse r = e.Response as HttpWebResponse;
                if (r == null) throw new DeckError("버튼판에 안 닿아. 리눅스 PC가 켜져 있는지 봐줘");
                int code = (int)r.StatusCode; string why = Text(r); r.Close();
                if (code == 403) throw new DeckError("리눅스 PC가 이 PC 주소를 막고 있어. 리눅스의 config.json에서 allow에 이 PC 주소를 넣어줘");
                if (code == 401)
                {
                    object j = null; try { j = Json.Read(why); } catch (FormatException) { }
                    if (Json.S(j, "error") == "time" && retry) { offset = Json.N(j, "now") - Now(); return Call(path, d, timeout, false); }
                    if (Json.S(j, "error") == "key") throw new DeckError("연결 코드가 안 맞아");
                }
                throw new DeckError("버튼판이 " + code + "로 답했어");
            }
            catch (IOException) { throw new DeckError("버튼판에 안 닿아. 리눅스 PC가 켜져 있는지 봐줘"); }
            object a; try { a = Json.Read(Open(key, "pc-down", text)); } catch (FormatException) { throw new DeckError("버튼판 답이 이상해"); }
            if (Json.S(a, "re") != nonce) throw new DeckError("예전 답이 다시 왔어. 안 썼어");   // 엿들은 옛 명령을 다시 보내는 걸 막음
            return a;
        }
        static string Text(WebResponse r) { using (StreamReader s = new StreamReader(r.GetResponseStream(), Encoding.UTF8)) return s.ReadToEnd(); }
    }

    // ------------------------------------------------------------ 윈도우에 시키기
    public static class Win
    {
        [StructLayout(LayoutKind.Sequential)] struct LASTINPUT { public uint size; public uint time; }
        [StructLayout(LayoutKind.Sequential)] struct MOUSE { public int dx, dy; public uint data, flags, time; public IntPtr extra; }
        [StructLayout(LayoutKind.Sequential)] struct KEYBD { public ushort vk, scan; public uint flags, time; public IntPtr extra; }
        [StructLayout(LayoutKind.Explicit)] struct ANY { [FieldOffset(0)] public MOUSE m; [FieldOffset(0)] public KEYBD k; }
        [StructLayout(LayoutKind.Sequential)] struct INPUT { public uint type; public ANY u; }
        [StructLayout(LayoutKind.Sequential)] struct MEMORY { public uint size, load; public ulong total, free, a, b, c, d, e; }
        delegate bool EachWindow(IntPtr w, IntPtr p);
        [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LASTINPUT i);
        [DllImport("user32.dll", SetLastError = true)] static extern uint SendInput(uint n, INPUT[] i, int size);
        [DllImport("user32.dll")] static extern uint MapVirtualKey(uint c, uint t);
        [DllImport("user32.dll")] static extern short GetAsyncKeyState(int k);
        [DllImport("user32.dll")] static extern bool EnumWindows(EachWindow f, IntPtr p);
        [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr w);
        [DllImport("user32.dll")] static extern bool IsWindow(IntPtr w);
        [DllImport("user32.dll")] static extern bool IsIconic(IntPtr w);
        [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr w, int c);
        [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr w);
        [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowTextW(IntPtr w, StringBuilder b, int n);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassNameW(IntPtr w, StringBuilder b, int n);
        [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr w, out uint pid);
        [DllImport("user32.dll")] static extern IntPtr OpenInputDesktop(uint f, bool h, uint a);
        [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr d);
        [DllImport("user32.dll")] static extern bool LockWorkStation();
        [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr w, int a, out int v, int n);
        [DllImport("kernel32.dll")] static extern bool GetSystemTimes(out long idle, out long kernel, out long user);
        [DllImport("kernel32.dll")] static extern bool GlobalMemoryStatusEx(ref MEMORY m);
        [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(uint a, bool h, uint pid);
        [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
        [DllImport("advapi32.dll", SetLastError = true)] static extern bool OpenProcessToken(IntPtr p, uint a, out IntPtr t);
        [DllImport("shlwapi.dll", CharSet = CharSet.Unicode)] static extern int AssocQueryStringW(uint f, int s, string a, string x, StringBuilder o, ref uint n);

        // 까만 창을 누르면 윈도우가 프로그램을 멈춰 세워서, 이 창에서만 그 기능을 끔
        [DllImport("kernel32.dll")] static extern IntPtr GetStdHandle(int n);
        [DllImport("kernel32.dll")] static extern bool GetConsoleMode(IntPtr h, out uint m);
        [DllImport("kernel32.dll")] static extern bool SetConsoleMode(IntPtr h, uint m);
        public static void NoFreeze() { try { uint m; IntPtr h = GetStdHandle(-10); if (GetConsoleMode(h, out m)) SetConsoleMode(h, (m & ~0x40u) | 0x80u); } catch (Exception) { } }

        // ---- 사람이 마지막으로 만진 때. 무슨 키인지는 안 보고, 여기서 대신 누른 것은 뺌
        static int lastSeen, lastHuman, lastOurs; static bool started;
        static readonly object idleLock = new object();
        public static double Idle()
        {
            LASTINPUT i = new LASTINPUT(); i.size = 8;
            if (!GetLastInputInfo(ref i)) return -1;
            lock (idleLock)
            {
                int t = unchecked((int)i.time);
                if (!started) { started = true; lastSeen = lastHuman = t; }
                else if (t != lastSeen) { lastSeen = t; if (Math.Abs(unchecked(t - lastOurs)) > 250) lastHuman = t; }
                return Math.Max(0, unchecked(Environment.TickCount - lastHuman)) / 1000.0;
            }
        }
        static bool Send(params INPUT[] a)
        {
            Idle();   // 방금 사람이 만진 것이 있으면 먼저 적어 둠
            lock (idleLock) lastOurs = Environment.TickCount;
            bool ok = SendInput((uint)a.Length, a, Marshal.SizeOf(typeof(INPUT))) == a.Length;
            lock (idleLock) lastOurs = Environment.TickCount;
            return ok;
        }

        public static bool Locked() { IntPtr d = OpenInputDesktop(0, false, 1); if (d == IntPtr.Zero) return true; CloseDesktop(d); return false; }

        // ---- 창
        public static string Title(IntPtr w) { StringBuilder b = new StringBuilder(512); GetWindowTextW(w, b, 512); return b.ToString(); }
        static string Class(IntPtr w) { StringBuilder b = new StringBuilder(200); GetClassNameW(w, b, 200); return b.ToString(); }
        public static string Program(IntPtr w)
        {
            uint pid; GetWindowThreadProcessId(w, out pid); if (pid == 0) return "";
            try { using (Process p = Process.GetProcessById((int)pid)) return p.ProcessName.ToLowerInvariant(); } catch (Exception) { return ""; }
        }
        public static List<IntPtr> Windows()
        {
            List<IntPtr> l = new List<IntPtr>();
            EnumWindows(delegate(IntPtr w, IntPtr p)
            {
                int hidden = 0; try { DwmGetWindowAttribute(w, 14, out hidden, 4); } catch (Exception) { hidden = 0; }
                if (IsWindowVisible(w) && hidden == 0 && Title(w).Length > 0) l.Add(w);
                return true;
            }, IntPtr.Zero);
            return l;
        }
        public static IntPtr Front() { return GetForegroundWindow(); }
        public static bool Raise(IntPtr w)
        {
            if (!IsWindow(w)) return false;
            if (IsIconic(w)) ShowWindow(w, 9);
            for (int i = 0; i < 4; i++)
            {
                if (GetForegroundWindow() == w) return true;
                if (i > 0) { INPUT[] a = new INPUT[1]; Send(a); }   // 뒤에 있는 프로그램은 창을 못 올리게 막혀 있어서, 아무것도 안 누르는 입력을 하나 보냄
                SetForegroundWindow(w); Thread.Sleep(60);
            }
            return GetForegroundWindow() == w;
        }
        static bool Browser(string p) { return p == "chrome" || p == "msedge" || p == "firefox" || p == "whale" || p == "brave"; }
        public static bool IsClaude(IntPtr w) { return w != IntPtr.Zero && Program(w) == "claude" && Class(w).StartsWith("Chrome_WidgetWin", StringComparison.Ordinal); }
        public static bool RaiseClaude() { foreach (IntPtr w in Windows()) if (IsClaude(w)) return Raise(w); return false; }

        // ---- 키
        static readonly Dictionary<string, int> VK = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase) {
            {"ctrl",0xA2},{"control",0xA2},{"shift",0xA0},{"alt",0xA4},{"win",0x5B},{"rctrl",0xA3},{"ralt",0xA5},{"rshift",0xA1},
            {"left",0x25},{"up",0x26},{"right",0x27},{"down",0x28},{"home",0x24},{"end",0x23},{"pageup",0x21},{"pagedown",0x22},{"insert",0x2D},{"delete",0x2E},
            {"tab",9},{"enter",13},{"esc",27},{"space",32},{"backspace",8},{"print",0x2C},{"menu",0x5D},{"capslock",0x14},{"pause",0x13},
            {"plus",0xBB},{"comma",0xBC},{"minus",0xBD},{"period",0xBE},{"semicolon",0xBA},{"slash",0xBF},{"grave",0xC0},{"bracketleft",0xDB},{"backslash",0xDC},{"bracketright",0xDD},{"apostrophe",0xDE},
            {"play",0xB3},{"next",0xB0},{"prev",0xB1},{"mediastop",0xB2},{"volup",0xAF},{"voldown",0xAE},{"volmute",0xAD},{"back",0xA6},{"forward",0xA7},{"refresh",0xA8}};
        static readonly HashSet<int> Far = new HashSet<int> { 0x5B, 0x5D, 0xA3, 0xA5, 0x25, 0x26, 0x27, 0x28, 0x24, 0x23, 0x21, 0x22, 0x2D, 0x2E, 0x2C, 0xB0, 0xB1, 0xB2, 0xB3, 0xAD, 0xAE, 0xAF, 0xA6, 0xA7, 0xA8 };
        public static int Code(string k)
        {
            int v; if (VK.TryGetValue(k, out v)) return v;
            if (k.Length == 1 && (k[0] >= '0' && k[0] <= '9')) return k[0];
            if (k.Length == 1 && char.ToUpperInvariant(k[0]) >= 'A' && char.ToUpperInvariant(k[0]) <= 'Z') return char.ToUpperInvariant(k[0]);
            if ((k[0] == 'F' || k[0] == 'f') && int.TryParse(k.Substring(1), out v) && v >= 1 && v <= 24) return 0x6F + v;
            return 0;
        }
        static INPUT Key(int vk, bool up) { INPUT i = new INPUT(); i.type = 1; i.u.k.vk = (ushort)vk; i.u.k.scan = (ushort)MapVirtualKey((uint)vk, 0); i.u.k.flags = (uint)((Far.Contains(vk) ? 1 : 0) | (up ? 2 : 0)); return i; }
        public static void Hold(int vk, bool down) { if (!Send(Key(vk, !down))) throw new DeckError("키를 못 눌렀어"); }
        public static void Press(string combo)
        {
            string[] p = combo.Split('+'); int[] c = new int[p.Length];
            for (int i = 0; i < p.Length; i++) if ((c[i] = Code(p[i])) == 0) throw new DeckError("모르는 키야: " + p[i]);
            List<INPUT> a = new List<INPUT>();
            foreach (int m in new int[] { 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C }) if ((GetAsyncKeyState(m) & 0x8000) != 0) a.Add(Key(m, true));   // 사람이 누르고 있던 Ctrl 같은 것이 섞이지 않게
            for (int i = 0; i < c.Length; i++) a.Add(Key(c[i], false));
            for (int i = c.Length - 1; i >= 0; i--) a.Add(Key(c[i], true));
            if (!Send(a.ToArray())) throw new DeckError("키를 못 눌렀어");
        }
        // 관리자 권한으로 띄운 창에는 윈도우가 키를 안 넣어 줌. 조용히 실패하지 않게 먼저 봄
        public static void CanType()
        {
            uint pid; IntPtr w = GetForegroundWindow(); if (w == IntPtr.Zero) return;
            GetWindowThreadProcessId(w, out pid); IntPtr p = OpenProcess(0x1000, false, pid), t;
            if (p == IntPtr.Zero) return;
            try { if (OpenProcessToken(p, 8, out t)) CloseHandle(t); else if (Marshal.GetLastWin32Error() == 5) throw new DeckError("앞에 있는 창이 관리자 권한이라 윈도우가 키를 막아"); }
            finally { CloseHandle(p); }
        }
        public static void Lock() { if (!LockWorkStation()) throw new DeckError("잠그지 못했어"); }

        // ---- 열기
        public static void Shell(string file, string args)
        {
            try { ProcessStartInfo s = new ProcessStartInfo(file, args); s.UseShellExecute = true; s.WorkingDirectory = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile); using (Process p = Process.Start(s)) { } }
            catch (Exception) { throw new DeckError("못 열었어"); }
        }
        public static bool Knows(string scheme)
        {
            try { uint n = 512; StringBuilder b = new StringBuilder(512); if (AssocQueryStringW(0x1000, 4, scheme, null, b, ref n) == 0 && b.Length > 0) return true; } catch (Exception) { }
            using (RegistryKey k = Registry.ClassesRoot.OpenSubKey(scheme + "\\shell\\open\\command")) return k != null;
        }
        public static void Url(string u)
        {
            if (u.StartsWith("notion://", StringComparison.Ordinal) && !Knows("notion")) u = "https://" + u.Substring(9);
            if (!Regex.IsMatch(u, "^(https?|notion|claude)://[^\\s\"<>^`{|}]+$")) throw new DeckError("안 여는 주소야");
            Shell(u, "");
        }
        static string Chrome()
        {
            foreach (RegistryKey root in new RegistryKey[] { Registry.CurrentUser, Registry.LocalMachine })
                using (RegistryKey k = root.OpenSubKey("Software\\Microsoft\\Windows\\CurrentVersion\\App Paths\\chrome.exe"))
                { string p = k == null ? null : k.GetValue(null) as string; if (p != null && File.Exists(p.Trim('"'))) return p.Trim('"'); }
            return null;
        }
        static readonly Dictionary<string, IntPtr> own = new Dictionary<string, IntPtr>();
        public static void Focus(string title, string url, bool app)
        {
            IntPtr w;
            if (app && own.TryGetValue(url, out w) && Program(w) == "chrome" && Raise(w)) return;
            foreach (IntPtr x in Windows()) if (Title(x).IndexOf(title, StringComparison.OrdinalIgnoreCase) >= 0 && !IsClaude(x)) { if (!Raise(x)) throw new DeckError("창을 앞으로 못 가져왔어"); return; }
            string c = app ? Chrome() : null;
            if (c == null) { Url(url); return; }
            HashSet<IntPtr> old = new HashSet<IntPtr>(Windows());
            Shell(c, "--app=" + url);
            for (int i = 0; i < 40; i++)
            {
                Thread.Sleep(150);
                foreach (IntPtr x in Windows()) if (!old.Contains(x) && Program(x) == "chrome") { own[url] = x; Raise(x); return; }
            }
        }

        // ---- 시작 메뉴에 있는 프로그램만 이름으로 찾아서 켬
        static string Plain(string s) { return Regex.Replace(s.ToLowerInvariant(), "[^a-z0-9\\uac00-\\ud7a3]", ""); }
        static readonly Regex Skip = new Regex("uninstall|제거|readme|help|도움말|website|홈페이지|manual", RegexOptions.IgnoreCase);
        static int Fit(string name, string want) { string a = Plain(name), b = Plain(want); if (b.Length < 2 || Skip.IsMatch(name)) return 0; return a == b ? 3 : a.StartsWith(b, StringComparison.Ordinal) ? 2 : a.Contains(b) ? 1 : 0; }
        static void Links(string dir, List<string> o, int deep)
        {
            try { o.AddRange(Directory.GetFiles(dir, "*.lnk")); if (deep < 4) foreach (string d in Directory.GetDirectories(dir)) Links(d, o, deep + 1); } catch (Exception) { }
        }
        public static void App(string name)
        {
            if (name == "@terminal") { if (Has("wt.exe")) Shell("wt.exe", ""); else Shell("powershell.exe", ""); return; }
            if (name == "@files") { Shell("explorer.exe", ""); return; }
            List<string> l = new List<string>(); string best = null; int top = 0;
            Links(Environment.GetFolderPath(Environment.SpecialFolder.Programs), l, 0); Links(Environment.GetFolderPath(Environment.SpecialFolder.CommonPrograms), l, 0);
            foreach (string f in l)
            {
                string n = Path.GetFileNameWithoutExtension(f); int k = Fit(n, name);
                if (k > top || k == top && k > 0 && (n.Length < Path.GetFileNameWithoutExtension(best).Length || n.Length == Path.GetFileNameWithoutExtension(best).Length && string.CompareOrdinal(n, Path.GetFileNameWithoutExtension(best)) > 0)) { top = k; best = f; }
            }
            if (top >= 2) { Shell(best, ""); return; }
            string id = Store(name, top); if (id != null) { Shell("explorer.exe", "shell:AppsFolder\\" + id); return; }
            if (best == null) throw new DeckError("윈도우 시작 메뉴에 " + name + "이(가) 없어");
            Shell(best, "");
        }
        static bool Has(string exe) { foreach (string d in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';')) try { if (d.Length > 0 && File.Exists(Path.Combine(d.Trim('"'), exe))) return true; } catch (ArgumentException) { } return false; }
        static object Ask(object o, string m, System.Reflection.BindingFlags f, params object[] a) { return o.GetType().InvokeMember(m, f, null, o, a); }
        static string Store(string name, int top)   // 스토어에서 깐 앱은 바로가기 파일이 없어서 앱 목록에서 찾음
        {
            try
            {
                object sh = Activator.CreateInstance(Type.GetTypeFromProgID("Shell.Application")), items = Ask(Ask(sh, "NameSpace", System.Reflection.BindingFlags.InvokeMethod, "shell:AppsFolder"), "Items", System.Reflection.BindingFlags.InvokeMethod);
                int n = (int)Ask(items, "Count", System.Reflection.BindingFlags.GetProperty); string id = null;
                for (int i = 0; i < n; i++)
                {
                    object x = Ask(items, "Item", System.Reflection.BindingFlags.InvokeMethod, i); int k = Fit((string)Ask(x, "Name", System.Reflection.BindingFlags.GetProperty), name);
                    if (k > top) { string p = (string)Ask(x, "Path", System.Reflection.BindingFlags.GetProperty); if (p.IndexOf('"') < 0) { top = k; id = p; } }
                }
                return id;
            }
            catch (Exception) { return null; }
        }

        // ---- 마이크 끄기
        [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class Devices { }
        [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IDevices { int EnumAudioEndpoints(int flow, int mask, out IntPtr list); [PreserveSig] int GetDefaultAudioEndpoint(int flow, int role, out IDevice d); }
        [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IDevice { [PreserveSig] int Activate(ref Guid id, int ctx, IntPtr p, [MarshalAs(UnmanagedType.IUnknown)] out object o); }
        [ComImport, Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IVolume
        {
            int a(IntPtr p); int b(IntPtr p); int c(out uint n); int d(float v, ref Guid g); int e(float v, ref Guid g); int f(out float v); int g(out float v);
            int h(uint c, float v, ref Guid g); int i(uint c, float v, ref Guid g); int j(uint c, out float v); int k(uint c, out float v);
            [PreserveSig] int SetMute([MarshalAs(UnmanagedType.Bool)] bool m, ref Guid g); [PreserveSig] int GetMute([MarshalAs(UnmanagedType.Bool)] out bool m);
        }
        public static bool MicMute()
        {
            IDevice d; object o; bool m; Guid id = new Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), none = Guid.Empty;
            try
            {
                if (((IDevices)(object)new Devices()).GetDefaultAudioEndpoint(1, 0, out d) != 0) throw new DeckError("윈도우에 마이크가 없어");
                if (d.Activate(ref id, 23, IntPtr.Zero, out o) != 0) throw new DeckError("마이크를 못 바꿨어");
                IVolume v = (IVolume)o; if (v.GetMute(out m) != 0 || v.SetMute(!m, ref none) < 0) throw new DeckError("마이크를 못 바꿨어");
                return !m;
            }
            catch (COMException) { throw new DeckError("마이크를 못 바꿨어"); }
        }

        // ---- 상태
        static long i0, t0;
        public static Dictionary<string, object> Stats()
        {
            Dictionary<string, object> d = new Dictionary<string, object>(); long i, k, u;
            if (GetSystemTimes(out i, out k, out u)) { if (t0 != 0 && k + u > t0) d["cpu"] = Math.Max(0, Math.Round(100.0 * (1 - (double)(i - i0) / (k + u - t0)))); i0 = i; t0 = k + u; }
            MEMORY m = new MEMORY(); m.size = (uint)Marshal.SizeOf(typeof(MEMORY)); if (GlobalMemoryStatusEx(ref m)) d["ram"] = (double)m.load;
            string g = Path.Combine(Environment.SystemDirectory, "nvidia-smi.exe");
            if (File.Exists(g))
            {
                string o = Out(g, "--query-gpu=utilization.gpu,temperature.gpu --format=csv,noheader,nounits", 3000); Match r = Regex.Match(o ?? "", "^\\s*(\\d+)\\s*,\\s*(\\d+)");
                if (r.Success) { d["gpu"] = double.Parse(r.Groups[1].Value); d["temp"] = double.Parse(r.Groups[2].Value); }
            }
            return d;
        }
        // 창 없이 돌리고 나온 글을 받음
        public static string Out(string file, string args, int wait)
        {
            try
            {
                ProcessStartInfo s = new ProcessStartInfo(file, args); s.UseShellExecute = false; s.CreateNoWindow = true; s.RedirectStandardOutput = true; s.RedirectStandardInput = true; s.StandardOutputEncoding = Encoding.UTF8;
                foreach (string k in new List<string>(System.Linq.Enumerable.Cast<string>(s.EnvironmentVariables.Keys))) if (k.StartsWith("CLAUDECODE", StringComparison.OrdinalIgnoreCase) || k.StartsWith("CLAUDE_CODE_", StringComparison.OrdinalIgnoreCase)) s.EnvironmentVariables.Remove(k);
                using (Process p = Process.Start(s))
                {
                    p.StandardInput.Close(); StringBuilder b = new StringBuilder(); ManualResetEvent end = new ManualResetEvent(false);
                    p.OutputDataReceived += delegate(object o, DataReceivedEventArgs e) { if (e.Data == null) end.Set(); else lock (b) b.Append(e.Data).Append('\n'); };
                    p.BeginOutputReadLine();
                    if (!p.WaitForExit(wait)) { try { p.Kill(); } catch (Exception) { } return null; }
                    end.WaitOne(1000); if (p.ExitCode != 0) return null; lock (b) return b.ToString();
                }
            }
            catch (Exception) { return null; }
        }
    }

    // ------------------------------------------------------------ 이 PC에서 도는 Claude Code 세션 (claude_jump.py와 같은 규칙)
    public class Talk
    {
        public string title = "", auto = "", cwd = "", said = ""; public double typed; public long at;
        public Talk Copy() { return (Talk)MemberwiseClone(); }
    }
    public class Sessions
    {
        const int Chunk = 524288;
        static readonly Regex Uuid = new Regex("^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$"), Remote = new Regex("^(?:session|cse)_([A-Za-z0-9_-]{4,80})$");
        readonly string dir; readonly string[] appDirs; readonly Func<string> agents; readonly Dictionary<string, Talk> seen = new Dictionary<string, Talk>();

        public Sessions(string dir, string[] appDirs, Func<string> agents) { this.dir = dir; this.appDirs = appDirs; this.agents = agents; }
        public static Sessions Here()
        {
            string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), roam = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), c = Environment.GetEnvironmentVariable("CLAUDE_CONFIG_DIR");
            List<string> apps = new List<string> { Path.Combine(roam, "Claude") };
            foreach (string p in Dirs(Path.Combine(local, "Claude-Data"), "claude_*")) apps.Add(p);
            foreach (string p in Dirs(Path.Combine(local, "Packages"), "Claude_*")) apps.Add(Path.Combine(p, "LocalCache\\Roaming\\Claude"));
            return new Sessions(string.IsNullOrEmpty(c) ? Path.Combine(home, ".claude") : c, apps.ToArray(), delegate
            {
                List<string> l = new List<string> { Path.Combine(home, ".local\\bin\\claude.exe") };
                foreach (string d in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';')) if (d.Length > 0 && d.IndexOf("WindowsApps", StringComparison.OrdinalIgnoreCase) < 0) { l.Add(d.Trim('"') + "\\claude.exe"); l.Add(d.Trim('"') + "\\claude.cmd"); }
                l.Add(Path.Combine(roam, "npm\\claude.cmd"));
                foreach (string f in l) if (File.Exists(f)) return f.EndsWith(".cmd", StringComparison.OrdinalIgnoreCase) ? Win.Out(Path.Combine(Environment.SystemDirectory, "cmd.exe"), "/d /s /c \"\"" + f + "\" agents --json\"", 10000) : Win.Out(f, "agents --json", 10000);
                return null;
            });
        }
        static string[] Dirs(string d, string pat) { try { return Directory.GetDirectories(d, pat); } catch (Exception) { return new string[0]; } }
        static string[] Files(string d, string pat) { try { return Directory.GetFiles(d, pat); } catch (Exception) { return new string[0]; } }
        static double Stamp(string s) { DateTime t; return DateTime.TryParse(s, CultureInfo.InvariantCulture, DateTimeStyles.AdjustToUniversal | DateTimeStyles.AssumeUniversal, out t) ? (t - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds : 0; }

        // 사람이 직접 한 말이나 대답이면 true. 도구 결과, 알림, 예약 실행은 아님
        static bool ByPerson(object d, bool rc, out double at, out string say)
        {
            at = 0; say = "";
            if (Json.S(d, "type") != "user" || Json.B(d, "isSidechain") || Json.B(d, "isMeta") || Json.B(d, "isCompactSummary")) return false;
            object o = Json.At(d, "origin"), turn = Json.At(d, "turnOrigin"), c = Json.At(Json.At(d, "message"), "content");
            bool human = Json.S(o, "kind") == "human" || turn as string == "human";
            if (!human && !rc && Json.S(d, "entrypoint").StartsWith("sdk", StringComparison.Ordinal)) return false;
            List<object> parts = c as List<object> ?? new List<object> { Json.Map("type", "text", "text", c as string ?? "") };
            foreach (object p in parts) if (Json.S(p, "type") == "tool_result")
                {
                    if (!Json.B(d, "toolDenialByPerson") && !Json.S(Json.At(d, "permissionDecision"), "source").StartsWith("user", StringComparison.Ordinal)) return false;
                    at = Stamp(Json.S(d, "timestamp")); return true;
                }
            if (Json.S(d, "rowSource") == "harness") return false;
            List<string> t = new List<string>(); foreach (object p in parts) if (Json.S(p, "type") == "text") t.Add(Json.S(p, "text"));
            say = string.Join(" ", t.ToArray()).Trim();
            if (Json.S(o, "kind") != "" || turn != null && turn as string != "sdk") { if (!human) return false; }
            else if (say.StartsWith("<", StringComparison.Ordinal) && !say.StartsWith("<command-", StringComparison.Ordinal) || say.StartsWith("[Request interrupted", StringComparison.Ordinal) || say.StartsWith("Caveat:", StringComparison.Ordinal)) return false;
            if (say.StartsWith("<", StringComparison.Ordinal)) { Match m = Regex.Match(say, "<command-args>(.*?)</command-args>", RegexOptions.Singleline); say = m.Success ? m.Groups[1].Value.Trim() : ""; }
            at = Stamp(Json.S(d, "timestamp")); return true;
        }
        static void Scan(string text, Talk i, bool rc)
        {
            foreach (string ln in text.Split('\n'))
            {
                if (ln.IndexOf("\"custom-title\"", StringComparison.Ordinal) < 0 && ln.IndexOf("\"ai-title\"", StringComparison.Ordinal) < 0 && ln.IndexOf("\"type\":\"user\"", StringComparison.Ordinal) < 0 && ln.IndexOf("\"type\": \"user\"", StringComparison.Ordinal) < 0) continue;
                object d; try { d = Json.Read(ln.Trim()); } catch (Exception) { continue; }
                string t = Json.S(d, "type"), v; double at; string say;
                if (t == "custom-title") { v = Json.S(d, "customTitle"); if (v != "") i.title = v; }
                else if (t == "ai-title") { v = Json.S(d, "aiTitle"); if (v != "") i.auto = v; }
                else if (t == "user") { if (i.cwd == "") i.cwd = Json.S(d, "cwd"); if (ByPerson(d, rc, out at, out say) && at >= i.typed) { i.typed = at; if (say != "") i.said = say.Length > 200 ? say.Substring(0, 200) : say; } }
            }
        }
        static byte[] Part(FileStream f, long a, long b) { byte[] o = new byte[b - a]; f.Position = a; int n = 0, r; while (n < o.Length && (r = f.Read(o, n, o.Length - n)) > 0) n += r; if (n < o.Length) Array.Resize(ref o, n); return o; }
        // 파일을 끝에서부터, 사람이 한 말이 나올 때까지만 읽음. 다음부터는 늘어난 만큼만
        Talk Read(string path, bool rc)
        {
            string k = path + (rc ? "|rc" : ""); Talk old; seen.TryGetValue(k, out old);
            using (FileStream f = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            {
                long size = f.Length;
                if (old != null && old.at <= size && old.typed > 0)
                {
                    if (old.at == size) return old;
                    byte[] b = Part(f, old.at, size); int whole = Array.LastIndexOf(b, (byte)10) + 1; Talk n = old.Copy(); Scan(Encoding.UTF8.GetString(b, 0, whole), n, rc); n.at = old.at + whole; seen[k] = n; return n;
                }
                Talk i = new Talk(), first; byte[] rest = new byte[0]; long end = size, tail = -1;
                if (size > 65536) { byte[] h = Part(f, 0, 65536); Scan(Encoding.UTF8.GetString(h, 0, Array.LastIndexOf(h, (byte)10) + 1), i, rc); }
                first = i.Copy(); i.title = i.auto = i.said = "";
                while (end > 0)
                {
                    long start = Math.Max(0, end - Chunk); byte[] a = Part(f, start, end), b = new byte[a.Length + rest.Length]; Buffer.BlockCopy(a, 0, b, 0, a.Length); Buffer.BlockCopy(rest, 0, b, a.Length, rest.Length);
                    if (tail < 0) tail = start + Array.LastIndexOf(b, (byte)10) + 1;
                    int cut = start == 0 ? 0 : Array.IndexOf(b, (byte)10) + 1; Talk g = new Talk(); g.cwd = i.cwd; Scan(Encoding.UTF8.GetString(b, cut, b.Length - cut), g, rc);
                    if (i.title == "") i.title = g.title; if (i.auto == "") i.auto = g.auto; if (i.said == "") i.said = g.said; if (i.cwd == "") i.cwd = g.cwd;   // 뒤에서부터 읽으니 먼저 나온 게 최신
                    i.typed = g.typed; if (g.typed > 0) break;
                    rest = new byte[cut]; Buffer.BlockCopy(b, 0, rest, 0, cut); end = start;
                }
                if (i.title == "") i.title = first.title; if (i.auto == "") i.auto = first.auto; if (i.said == "") i.said = first.said;
                i.at = Math.Max(0, tail); seen[k] = i; return i;
            }
        }
        static string Base(string p) { p = p.TrimEnd('/', '\\'); return p.Substring(p.LastIndexOfAny(new char[] { '/', '\\' }) + 1); }
        static string Label(Talk i, string name, string cwd)
        {
            string b = Base(cwd != "" ? cwd : i.cwd);
            if (name != "" && !(b != "" && Regex.IsMatch(name, "^" + Regex.Escape(b) + "-[0-9a-f]{2}$"))) return name;
            string s = Regex.Replace(i.said, "\\s+", " ").Trim(); if (s.Length > 28) s = s.Substring(0, 28);
            return i.title != "" ? i.title : i.auto != "" ? i.auto : s != "" ? s : b != "" ? b : name;
        }
        string Local(string sid)   // 앱에서 만든 세션이면 앱 안의 번호
        {
            foreach (string a in appDirs) foreach (string x in Dirs(Path.Combine(a, "claude-code-sessions"), "*")) foreach (string y in Dirs(x, "*")) foreach (string f in Files(y, "local_*.json"))
                            try
                            {
                                object d = Json.Read(File.ReadAllText(f, Encoding.UTF8)); List<object> o = Json.At(d, "priorCliSessionIds") as List<object>;
                                if (Json.S(d, "cliSessionId") != sid && (o == null || !o.Contains(sid))) continue;
                                string u = Path.GetFileNameWithoutExtension(f).Substring(6); if (Uuid.IsMatch(u)) return u;
                            }
                            catch (Exception) { }
            return null;
        }
        readonly Dictionary<string, string> locals = new Dictionary<string, string>();
        public Dictionary<string, object> List()
        {
            List<object> rows = new List<object>(), all = null; string s = agents();
            try { all = s == null ? null : Json.Read(s.Trim()) as List<object>; } catch (Exception) { }
            if (all != null) foreach (object r in all)
                {
                    string id = Json.S(r, "sessionId"), rid = null, cwd = Json.S(r, "cwd"); double pid = Json.N(r, "pid"); if (!Uuid.IsMatch(id) || pid <= 0) continue;
                    try { Match m = Remote.Match(Json.S(Json.Read(File.ReadAllText(Path.Combine(dir, "sessions", ((long)pid) + ".json"), Encoding.UTF8)), "bridgeSessionId")); if (m.Success) rid = m.Groups[1].Value; } catch (Exception) { }
                    Talk t = null; foreach (string p in Dirs(Path.Combine(dir, "projects"), "*")) if (t == null && File.Exists(Path.Combine(p, id + ".jsonl"))) try { t = Read(Path.Combine(p, id + ".jsonl"), rid != null); } catch (IOException) { }
                    if (t == null || t.typed <= 0 || cwd.Replace('\\', '/').Contains("/.claude-mem") || t.cwd.Replace('\\', '/').Contains("/.claude-mem")) continue;
                    string loc; if (!locals.TryGetValue(id, out loc)) locals[id] = loc = Local(id);
                    string n = Label(t, Json.S(r, "name"), cwd);
                    rows.Add(Json.Map("id", id, "name", n.Length > 60 ? n.Substring(0, 60) : n, "typed", t.typed, "status", Json.S(r, "status"), "permission", Json.S(r, "waitingFor").Contains("permission"), "remote", rid, "local", loc));
                }
            return Json.Map("ok", all != null, "rows", rows);
        }
        // 앱이 링크를 거절했다고 기록에 남겼는지
        public Dictionary<string, long> LogMarks()
        {
            Dictionary<string, long> d = new Dictionary<string, long>(); string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            List<string> l = new List<string> { Path.Combine(local, "Claude\\Logs\\main.log") }; foreach (string a in appDirs) l.Add(Path.Combine(a, "logs\\main.log"));
            foreach (string f in l) if (File.Exists(f)) d[f] = new FileInfo(f).Length;
            return d;
        }
        static readonly Regex No = new Regex("claudeURLHandler:.*(?:gated off|unrecognized|unsupported|invalid|failed)", RegexOptions.IgnoreCase);
        public static bool Refused(Dictionary<string, long> marks)
        {
            foreach (KeyValuePair<string, long> m in marks) try { using (FileStream f = new FileStream(m.Key, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete)) { long a = m.Value <= f.Length ? m.Value : 0; if (No.IsMatch(Encoding.UTF8.GetString(Part(f, a, Math.Min(f.Length, a + 200000))))) return true; } } catch (IOException) { }
            return false;
        }
    }

    // ------------------------------------------------------------ 도는 부분
    public class Helper
    {
        readonly Link link; readonly string name; readonly Action<string> say; readonly Sessions ses = Sessions.Here();
        volatile bool stop, look, mine; readonly object talkLock = new object(); int held; DateTime heldTill; string lastSaid = ""; bool up;
        public Helper(string host, int port, string key, string name, Action<string> say) { link = new Link(host, port, key); this.name = name; this.say = say ?? delegate(string t) { try { Console.WriteLine(t); } catch (IOException) { } }; }

        void Say(string s) { lock (this) { if (s == lastSaid) return; lastSaid = s; } say(DateTime.Now.ToString("HH:mm:ss ") + s); }
        // 처음 붙을 때 한 번 해 보기. 안 되면 까닭이 DeckError로 나옴
        public void Try() { link.Call("/pc/here", State(), 8000); }

        Dictionary<string, object> State()
        {
            IntPtr w = Win.Front(); bool lk = Win.Locked();
            return Json.Map("name", name, "idle", Win.Idle(), "locked", lk, "app", !lk && Win.IsClaude(w) ? Win.Title(w) : null);
        }

        public void Run()
        {
            Thread a = new Thread(Commands), b = new Thread(Rows); a.SetApartmentState(ApartmentState.STA); a.IsBackground = b.IsBackground = true; a.Start(); b.Start();
            AppDomain.CurrentDomain.ProcessExit += delegate { Release(); };
            try { Here(); } finally { stop = true; Release(); }
        }
        public void Stop() { stop = true; Release(); }

        // 만지는 순간에는 바로, 아니면 4초마다 알림
        void Here()
        {
            double was = 0; DateTime next = DateTime.MinValue, quick = DateTime.MinValue; string app = null; int bad = 0;
            while (!stop)
            {
                double i = Win.Idle(); IntPtr w = Win.Front(); string t = Win.IsClaude(w) ? Win.Title(w) : null; DateTime n = DateTime.UtcNow;
                bool back = i >= 0 && i < 1 && (was > 3 || !mine) && n > quick; if (held != 0 && n > heldTill) Release();
                if (n >= next || back || t != app && n > quick)
                {
                    was = i; app = t; quick = n.AddSeconds(1);
                    try
                    {
                        object r = link.Call("/pc/here", State(), 8000); bad = 0; look = Json.B(r, "look"); mine = Json.B(r, "mine"); next = DateTime.UtcNow.AddSeconds(4);
                        if (!up) { up = true; Say("버튼판에 붙었어. 이 창은 작게 내려 두면 돼. 닫으면 끊겨."); }
                    }
                    catch (DeckError e) { up = false; look = false; Release(); Say(e.Message + ". 계속 다시 해볼게."); bad++; next = DateTime.UtcNow.AddSeconds(Math.Min(30, 3 * bad)); quick = next; }
                }
                else if (i > was) was = i;
                Thread.Sleep(250);
            }
        }
        // 세션 목록과 CPU. 아이패드가 켜져 있을 때만 읽음
        void Rows()
        {
            while (!stop)
            {
                if (look)
                    try { Dictionary<string, object> d = ses.List(); d["name"] = name; d["stats"] = Win.Stats(); link.Call("/pc/rows", d, 8000); }
                    catch (DeckError) { }
                    catch (Exception e) { Say("세션을 못 읽었어 (" + e.GetType().Name + ")"); }
                for (int i = 0; i < 20 && !stop; i++) Thread.Sleep(250);
            }
        }
        void Commands()
        {
            while (!stop)
            {
                object r; try { r = link.Call("/pc/wait", Json.Map("name", name), 35000); } catch (DeckError) { Thread.Sleep(2000); continue; }
                object c = Json.At(r, "cmd"); if (c == null) continue;
                string msg = ""; bool ok = true;
                try { msg = Act(c); } catch (DeckError e) { ok = false; msg = e.Message; } catch (Exception e) { ok = false; msg = "윈도우에서 오류가 났어 (" + e.GetType().Name + ")"; }
                try { link.Call("/pc/done", Json.Map("id", Json.S(c, "id"), "ok", ok, "msg", msg), 8000); } catch (DeckError) { }
            }
        }

        public string Act(object c)
        {
            string d = Json.S(c, "do");
            if (d == "talk" && !Json.B(c, "down")) { Release(); return ""; }
            if (Win.Locked()) throw new DeckError("윈도우가 잠겨 있어");
            if (d == "url") { Win.Url(Json.S(c, "url")); return ""; }
            if (d == "share") { string p = Json.S(c, "path"); if (!Regex.IsMatch(p, "^\\\\\\\\[A-Za-z0-9._-]+(\\\\[^\\\\/:*?\"<>|]+)*\\\\?$")) throw new DeckError("안 여는 주소야"); Win.Shell("explorer.exe", "\"" + p + "\""); return ""; }
            if (d == "focus") { Win.Focus(Json.S(c, "title"), Json.S(c, "url"), Json.B(c, "app")); return ""; }
            if (d == "app") { Win.App(Json.S(c, "name")); return ""; }
            if (d == "lock") { Win.Lock(); return ""; }
            if (d == "micmute") return Win.MicMute() ? "윈도우 마이크 껐어" : "윈도우 마이크 켰어";
            if (d == "keys")
            {
                string[] k = Json.S(c, "keys").Split(' '); if (k.Length > 30) throw new DeckError("키가 너무 많아");
                foreach (string x in k) foreach (string y in x.Split('+')) if (Win.Code(y == "" ? "?" : y) == 0) throw new DeckError("모르는 키야: " + y);
                if (!Json.B(c, "any")) Win.CanType();
                foreach (string x in k) { Win.Press(x); if (k.Length > 1) Thread.Sleep(30); }
                return "";
            }
            if (d == "talk")
            {
                if (!Win.IsClaude(Win.Front())) throw new DeckError("윈도우에서 클로드 앱을 먼저 앞에 띄우고 눌러줘");
                int vk = Win.Code(Json.S(c, "key")); if (vk == 0) throw new DeckError("모르는 키야");
                lock (talkLock) { if (held == 0) { Win.Hold(vk, true); held = vk; } heldTill = DateTime.UtcNow.AddSeconds(118); }
                return "";
            }
            if (d == "session")
            {
                string u = Json.S(c, "link"), web = Json.S(c, "web"), note = "윈도우에 클로드 앱이 없어서 ";
                if (Win.Knows("claude"))
                {
                    Dictionary<string, long> m = ses.LogMarks(); Win.Url(u); bool no = false, front = false;
                    for (int i = 0; i < 12 && !no; i++) { Thread.Sleep(120); no = Sessions.Refused(m); if (!front && i > 1) front = Win.RaiseClaude(); }
                    if (!no) return ""; note = "앱이 이 세션을 안 열어서 ";
                }
                if (web == "") throw new DeckError(note + "못 열었어");
                Win.Url(web); return note + "브라우저로 열었어";
            }
            throw new DeckError("모르는 명령이야. 윈도우 쪽 파일도 새 버전으로 바꿔줘");
        }
        void Release() { lock (talkLock) { if (held == 0) return; try { Win.Hold(held, false); } catch (DeckError) { try { Win.Hold(held, false); } catch (DeckError) { } } held = 0; } }
    }
}
