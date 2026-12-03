using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

namespace AgentProxy
{
    internal sealed class DshConfigCleaner
    {
        private const string SkillName = "agentproxy";
        private const string PatchName = "cordis.patch.yml";
        private const string BeginMark = "# >>> AgentProxy";
        private const string EndMark = "# <<< AgentProxy";
        private static readonly string[] SkillFiles = { "SKILL.md", "rules.md" };
        private static readonly Regex StateHome = new Regex("\"dsh_home\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"");

        private readonly string home;

        public DshConfigCleaner(string home)
        {
            this.home = home;
        }

        public static DshConfigCleaner ForCurrentUser(string stateFile)
        {
            string recorded = RecordedHome(stateFile);
            if (!string.IsNullOrEmpty(recorded)) return new DshConfigCleaner(recorded);
            string configured = Environment.GetEnvironmentVariable("DSH_HOME");
            if (!string.IsNullOrEmpty(configured)) return new DshConfigCleaner(configured);
            return new DshConfigCleaner(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".dsh"));
        }

        public static string RecordedHome(string stateFile)
        {
            try
            {
                if (!File.Exists(stateFile)) return null;
                Match match = StateHome.Match(File.ReadAllText(stateFile, Encoding.UTF8));
                return match.Success ? Regex.Unescape(match.Groups[1].Value) : null;
            }
            catch (Exception)
            {
                return null;
            }
        }

        public string Clean()
        {
            var problems = new List<string>();
            Try(problems, "скилл", RemoveSkill);
            Try(problems, "MCP-сервер", RemoveServer);
            return problems.Count == 0 ? null : string.Join("; ", problems.ToArray());
        }

        private static void Try(List<string> problems, string what, Action action)
        {
            try
            {
                action();
            }
            catch (Exception error)
            {
                problems.Add(what + ": " + error.Message);
            }
        }

        private void RemoveSkill()
        {
            string skills = Path.Combine(home, "skills");
            string folder = Path.Combine(skills, SkillName);
            if (!Directory.Exists(folder)) return;
            if (IsLink(skills) || IsLink(folder)) return;
            foreach (string name in SkillFiles)
            {
                string file = Path.Combine(folder, name);
                if (File.Exists(file)) File.Delete(file);
            }
            if (Directory.GetFileSystemEntries(folder).Length == 0) Directory.Delete(folder);
        }

        private static bool IsLink(string path)
        {
            return (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0;
        }

        private void RemoveServer()
        {
            string path = Path.Combine(home, PatchName);
            if (!File.Exists(path)) return;
            string text = File.ReadAllText(path, new UTF8Encoding(false, true));
            if (text.Length > 0 && text[0] == '\uFEFF') text = text.Substring(1);
            text = text.Replace("\r\n", "\n");
            if (text.EndsWith("\n", StringComparison.Ordinal)) text = text.Substring(0, text.Length - 1);
            string[] lines = text.Split('\n');
            int begin = -1;
            int end = -1;
            for (int i = 0; i < lines.Length; i++)
            {
                if (lines[i].StartsWith(BeginMark, StringComparison.Ordinal))
                {
                    if (begin >= 0) throw new InvalidOperationException(path + ": две метки начала блока AgentProxy");
                    begin = i;
                }
                if (lines[i].StartsWith(EndMark, StringComparison.Ordinal))
                {
                    if (end >= 0) throw new InvalidOperationException(path + ": две метки конца блока AgentProxy");
                    end = i;
                }
            }
            if (begin < 0 && end < 0) return;
            if (begin < 0 || end < begin) throw new InvalidOperationException(path + ": метки блока AgentProxy испорчены");
            var rest = new List<string>();
            for (int i = 0; i < lines.Length; i++)
            {
                if (i < begin || i > end) rest.Add(lines[i]);
            }
            while (rest.Count > 0 && rest[rest.Count - 1].Trim().Length == 0) rest.RemoveAt(rest.Count - 1);
            bool anyText = false;
            bool anyContent = false;
            foreach (string line in rest)
            {
                string trimmed = line.Trim();
                if (trimmed.Length == 0) continue;
                anyText = true;
                if (!trimmed.StartsWith("#", StringComparison.Ordinal) && trimmed != "---") anyContent = true;
            }
            if (!anyText && !IsLink(path))
            {
                File.Delete(path);
                return;
            }
            if (!anyContent) rest.Add("[]");
            Save(path, string.Join("\n", rest.ToArray()) + "\n");
        }

        private static void Save(string path, string text)
        {
            if (IsLink(path))
            {
                File.WriteAllText(path, text, new UTF8Encoding(false));
                return;
            }
            string temporary = path + ".agentproxy-" + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.WriteAllText(temporary, text, new UTF8Encoding(false));
                File.Replace(temporary, path, null);
            }
            finally
            {
                if (File.Exists(temporary)) File.Delete(temporary);
            }
        }
    }
}
