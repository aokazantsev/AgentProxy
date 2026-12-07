using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace AgentProxy
{
    internal sealed class OpencodeConfigCleaner
    {
        private const string ServerName = "agentproxy";
        private const string SkillName = "agentproxy";
        private const string ConfigName = "opencode.json";
        private static readonly string[] SkillFiles = { "SKILL.md", "rules.md" };
        private static readonly Regex StateDir = new Regex("\"config_dir\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"");
        private static readonly Regex StateCreated = new Regex("\"created_file\"\\s*:\\s*(true|false)");

        private readonly string configDirectory;
        private readonly bool createdFile;

        public OpencodeConfigCleaner(string configDirectory) : this(configDirectory, false)
        {
        }

        public OpencodeConfigCleaner(string configDirectory, bool createdFile)
        {
            this.configDirectory = configDirectory;
            this.createdFile = createdFile;
        }

        public static OpencodeConfigCleaner ForCurrentUser(string stateFile)
        {
            string recorded = RecordedDirectory(stateFile);
            if (!string.IsNullOrEmpty(recorded)) return new OpencodeConfigCleaner(recorded, RecordedCreated(stateFile));
            string configured = Environment.GetEnvironmentVariable("OPENCODE_CONFIG_DIR");
            if (!string.IsNullOrEmpty(configured)) return new OpencodeConfigCleaner(configured);
            string xdg = Environment.GetEnvironmentVariable("XDG_CONFIG_HOME");
            if (!string.IsNullOrEmpty(xdg))
            {
                try
                {
                    return new OpencodeConfigCleaner(Path.Combine(xdg, "opencode"));
                }
                catch (ArgumentException)
                {
                    return null;
                }
            }
            string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            return new OpencodeConfigCleaner(Path.Combine(home, ".config", "opencode"));
        }

        public static bool RecordedCreated(string stateFile)
        {
            try
            {
                if (!File.Exists(stateFile)) return false;
                Match match = StateCreated.Match(File.ReadAllText(stateFile, Encoding.UTF8));
                return match.Success && match.Groups[1].Value == "true";
            }
            catch (Exception)
            {
                return false;
            }
        }

        public static string RecordedDirectory(string stateFile)
        {
            try
            {
                if (!File.Exists(stateFile)) return null;
                Match match = StateDir.Match(File.ReadAllText(stateFile, Encoding.UTF8));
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
            string skills = Path.Combine(configDirectory, "skills");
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
            string path = Path.Combine(configDirectory, ConfigName);
            if (!File.Exists(path)) return;
            string text = File.ReadAllText(path, new UTF8Encoding(false, true));
            if (string.IsNullOrWhiteSpace(text)) return;
            var serializer = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
            var data = serializer.DeserializeObject(text) as Dictionary<string, object>;
            if (data == null) throw new InvalidDataException(path + " не объект JSON");
            object mcpValue;
            var mcp = data.TryGetValue("mcp", out mcpValue) ? mcpValue as Dictionary<string, object> : null;
            if (mcp == null) return;
            object serversValue;
            var servers = mcp.TryGetValue("servers", out serversValue) ? serversValue as Dictionary<string, object> : null;
            if (servers == null || !servers.Remove(ServerName)) return;
            if (servers.Count == 0) mcp.Remove("servers");
            if (mcp.Count == 0) data.Remove("mcp");
            if (data.Count == 0)
            {
                if (createdFile && !IsLink(path)) File.Delete(path);
                else Save(path, "{}\n");
                return;
            }
            Save(path, JsonWriter.Write(data) + "\n");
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
