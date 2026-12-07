using System.Collections.Generic;
using System.IO;

namespace AgentProxy
{
    internal static class UninstallProfile
    {
        public const string ConfirmDetails =
            "MCP-сервер, скилл и хуки Claude Code, MCP-сервер и скилл DeepSeek Harness и OpenCode, которые поставил AgentProxy, будут сняты; чужие хуки и настройки останутся. "
            + "Удалятся история запросов, правила подмены и корневой сертификат прокси: после повторной установки сертификат на устройства придётся поставить заново.";

        public static void Remove(string installDirectory, List<string> problems)
        {
            bool stopped = EngineProcesses.StopAll(installDirectory);
            UninstallLog.Append("engine stopped: " + stopped);
            if (!stopped) problems.Add("движок не закрылся");
            EngineCliResult result = EngineCli.Run(installDirectory, "claude uninstall");
            UninstallLog.Append("claude uninstall: " + result.Describe());
            if (!result.Succeeded)
            {
                string fallback = ClaudeConfigCleaner.ForCurrentUser().Clean();
                UninstallLog.Append("claude fallback cleanup: " + (fallback ?? "done"));
                if (fallback != null) problems.Add("интеграция с Claude Code снята не полностью: " + fallback);
            }
            string dshState = Path.Combine(AppIdentity.DataDirectory, "dsh-integration.json");
            if (File.Exists(dshState))
            {
                DshConfigCleaner dshCleaner = DshConfigCleaner.ForCurrentUser(dshState);
                EngineCliResult dsh = EngineCli.Run(installDirectory, "dsh uninstall");
                UninstallLog.Append("dsh uninstall: " + dsh.Describe());
                if (!dsh.Succeeded)
                {
                    string fallback = dshCleaner.Clean();
                    UninstallLog.Append("dsh fallback cleanup: " + (fallback ?? "done"));
                    if (fallback != null) problems.Add("интеграция с DeepSeek Harness снята не полностью: " + fallback);
                }
            }
            string opencodeState = Path.Combine(AppIdentity.DataDirectory, "opencode-integration.json");
            if (!File.Exists(opencodeState)) return;
            OpencodeConfigCleaner opencodeCleaner = OpencodeConfigCleaner.ForCurrentUser(opencodeState);
            EngineCliResult opencode = EngineCli.Run(installDirectory, "opencode uninstall");
            UninstallLog.Append("opencode uninstall: " + opencode.Describe());
            if (!opencode.Succeeded)
            {
                string fallback = opencodeCleaner == null ? "недопустимый путь в XDG_CONFIG_HOME" : opencodeCleaner.Clean();
                UninstallLog.Append("opencode fallback cleanup: " + (fallback ?? "done"));
                if (fallback != null) problems.Add("интеграция с OpenCode снята не полностью: " + fallback);
            }
        }
    }
}
