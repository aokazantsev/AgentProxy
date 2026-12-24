using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace AgentProxy.Tests
{
    internal static class Tests
    {
        private static int failed;
        private static int passed;

        private static readonly string Sandbox = Path.Combine(Path.GetTempPath(), "AgentProxyTests-" + Guid.NewGuid().ToString("N"));

        private static int Main(string[] args)
        {
            if (args.Length > 0) return 2;
            try
            {
                Isolate();
                Run("restart delays grow and cap", RestartDelaysGrowAndCap);
                Run("restart failures reset after stable run", RestartResetsAfterStableRun);
                Run("busy port waits longer and maps to state", BusyPortPolicy);
                Run("settings parse values and fallbacks", SettingsParse);
                Run("settings keep unknown keys on save", SettingsKeepUnknownKeys);
                Run("settings validation", SettingsValidation);
                Run("engine status parse", EngineStatusParse);
                Run("tool call usage counts differences", ToolCallUsageDelta);
                Run("status of previous engine launch is stale", ToolCallUsageGeneration);
                Run("last crash block is extracted", LastCrashExtracted);
                Run("github release with digest", ReleaseWithDigest);
                Run("github release without digest", ReleaseWithoutDigest);
                Run("github release without asset fails", ReleaseWithoutAsset);
                Run("sha256 of file", Sha256OfFile);
                Run("installer downloads into its own folder", InstallerPathInOwnFolder);
                Run("install status text follows setup mode", InstallStartedText);
                Run("silent setup defaults", SilentDefaults);
                Run("silent setup overrides", SilentOverrides);
                Run("silent setup rejects unknown", SilentRejectsUnknown);
                Run("dash arguments become slash arguments", DashArguments);
                Run("readme silent commands parse with real options", ReadmeSilentCommands);
                Run("download verification", DownloadVerification);
                Run("previous install location comparison", PreviousLocation);
                Run("nested install locations", NestedLocations);
                Run("install target overlapping data folder is refused", TargetOverlappingDataFolder);
                Run("folder contents removed except uninstaller", ContentsRemovedExceptUninstaller);
                Run("install folder recognition", InstallFolderRecognition);
                Run("release versions compare numerically", ReleaseVersionsCompare);
                Run("install target refusals", TargetRefusals);
                Run("install target without access is refused", TargetWithoutAccess);
                Run("uninstall in progress is seen except the own process", UninstallInProgress);
                Run("second uninstall is refused and keeps the journal", SecondUninstallRefused);
                Run("uninstaller owns registration", OwnsRegistration);
                Run("dead registration is not an update", DeadRegistrationIsNotUpdate);
                Run("autostart default follows the update condition", AutostartDefaultFollowsTheUpdateCondition);
                Run("read-only files are removed", ReadOnlyFilesAreRemoved);
                Run("network errors are logged without addresses", NetworkErrorsAreLoggedWithoutAddresses);
                Run("http errors are logged with code", HttpErrorsAreLoggedWithCode);
                Run("stop closes every running copy", StopKillsEveryCopy);
                Run("kill stops a process and tolerates an exited one", KillStopsAndToleratesExited);
                Run("read-only cleanup skips a junction root", ReadOnlyCleanupOfAJunctionRoot);
                Run("restart stops in the background and starts once", RestartStopsInTheBackgroundAndStartsOnce);
                Run("exit during a restart waits for the engine to stop", ExitDuringARestartWaitsForTheEngineToStop);
                Run("tray reads claude status from engine cli", EngineCliClaudeRoundTrip);
                Run("json writer keeps doubles and refuses dates", JsonWriterNumbersAndDates);
                Run("json writer round trip", JsonWriterRoundTrip);
                Run("cleaner removes only our entries", CleanerRemovesOnlyOurs);
                Run("dsh cleaner removes only our block", DshCleanerRemovesOnlyOurs);
                Run("opencode cleaner removes only our entries", OpencodeCleanerRemovesOnlyOurs);
                Run("engine starts with tray start info and stops by token", EngineStartsWithTrayStartInfo);
                Run("usage counters round trip", UsageCountersRoundTrip);
                Run("usage packet shape", UsagePacketShape);
                Run("usage without consent keeps nothing", UsageWithoutConsent);
                Run("usage consent file", UsageConsentFile);
                Run("journal follows the end only when the user is there", JournalFollowsTheEndOnlyWhenTheUserIsThere);
                Run("usage counters merge after failed read", UsageMergeAfterFailedRead);
                Run("usage keeps six days and drops broken lines", UsageRetention);
                Run("usage final answers and sent revision", UsageSentRevision);
                Run("usage refusal from settings forgets at once", UsageSetConsentRefusal);
                Run("usage counters not saved after refusal", UsageSaveAfterRefusal);
                Run("usage re-enabled starts from scratch", UsageConsentReenabled);
                Run("usage state change unmarks today", UsageStateUnmarksToday);
                Run("usage send without consent keeps nothing", UsageSendWithoutConsent);
                Run("usage send marks answered days", UsageSendMarksAnsweredDays);
                Run("usage refusal during a send stops the rest", UsageRefusalDuringSend);
                Run("usage day changes at midnight", UsageMidnight);
                Run("usage counters written through a temporary file", UsageTemporaryFile);
                Run("usage consent on keeps counters", UsageConsentOnKeepsCounters);
                Run("usage stale temporary file", UsageStaleTemporaryFile);
                Run("usage file held without delete share", UsageHeldFile);
                Run("usage consent file off during send", UsageConsentFileOffDuringSend);
                Run("settings manual yield kept", SettingsManualYieldKept);
                Run("settings unchanged field already in file", SettingsAlreadyInFile);
                Run("setup consent write failure", SetupConsentWriteFailure);
                Run("usage answer after a hit during send", UsageHitDuringSend);
                Run("update check stamp and due time", UpdateCheckDue);
                Run("update watcher keeps switch and interval", UpdateWatcherSkips);
                Run("tool call usage reaches counters", ToolCallUsageApply);
                Run("auto update check switch", AutoUpdateCheckSwitch);
                Run("settings take only fields changed in the window", SettingsTakeChanges);
                Run("broken settings kept aside on save", SettingsBrokenKeptOnSave);
                Run("silent setup usage statistics option", SilentUsageStatistics);
                Run("setup log header once per run", SetupLogHeaderOncePerRun);
                Run("setup log keeps previous runs", SetupLogKeepsPreviousRuns);
                Run("setup log moves a large journal aside", SetupLogMovesLargeJournal);
                Run("setup log line of a second setup has no header", SetupLogLineWithoutHeader);
                Run("downloaded copy reused only with matching sha256", DownloadedCopyReuse);
                Run("rejected download held by another process keeps the verification text", RejectedLockedDownloadKeepsReason);
                Run("partial download removed quietly", PartialDownloadRemovedQuietly);
                Run("failed download leaves no partial file", FailedDownloadLeavesNoPartial);
                Console.WriteLine(passed + " passed, " + failed + " failed");
                return failed == 0 ? 0 : 1;
            }
            finally
            {
                RemoveSandbox();
            }
        }

        private static void Isolate()
        {
            Directory.CreateDirectory(Sandbox);
            Redirect(typeof(UserDataPaths), "Directory", null);
            Redirect(typeof(AppLog), "FilePath", "log.txt");
            Redirect(typeof(AppLog), "PreviousFilePath", "log.old.txt");
            Redirect(typeof(Usage), "IdPath", "usage-id.txt");
            Redirect(typeof(Usage), "DaysPath", "usage-days.txt");
            Redirect(typeof(UsageConsent), "FilePath", "usage-statistics.txt");
            Redirect(typeof(UsageConsent), "CountersPath", "usage-days.txt");
            Redirect(typeof(UpdateWatcher), "StampPath", "update-check.txt");
            Redirect(typeof(AutoUpdateCheck), "FilePath", "update-check-off.txt");
            Redirect(typeof(EngineSettings), "FilePath", "settings.json");
            Redirect(typeof(CrashReportConsent), "FilePath", "crash-reports-consent.txt");
            Redirect(typeof(EngineLogTail), "FilePath", "engine.log");
            Redirect(typeof(EngineRuntimeInfo), "FilePath", "engine-runtime.json");
            Redirect(typeof(SetupLog), "FilePath", "setup.log");
            Redirect(typeof(SetupLog), "PreviousFilePath", "setup.old.log");
            Redirect(typeof(UninstallLog), "FilePath", "uninstall.log");
            SetStaticField(typeof(Usage), "Endpoint", "http://127.0.0.1:9/usage");
        }

        private static void Redirect(Type type, string field, string name)
        {
            string path = name == null ? Sandbox : Path.Combine(Sandbox, name);
            FieldInfo info = type.GetField(field, BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
            if (info == null) throw new InvalidOperationException("no field " + type.Name + "." + field);
            info.SetValue(null, path);
            if ((string)info.GetValue(null) != path) throw new InvalidOperationException("not redirected " + type.Name + "." + field);
        }

        private static void RemoveSandbox()
        {
            try
            {
                if (Directory.Exists(Sandbox)) Directory.Delete(Sandbox, true);
            }
            catch (IOException)
            {
            }
        }

        [System.Runtime.InteropServices.DllImport("user32.dll")]
        private static extern IntPtr SendMessage(IntPtr window, int message, IntPtr wParam, IntPtr lParam);

        private static void JournalFollowsTheEndOnlyWhenTheUserIsThere()
        {
            Exception error = null;
            var thread = new System.Threading.Thread(() =>
            {
                try { JournalScenario(); }
                catch (Exception e) { error = e; }
            });
            thread.SetApartmentState(System.Threading.ApartmentState.STA);
            thread.Start();
            thread.Join();
            if (error != null) throw error;
        }

        private static void JournalScenario()
        {
            string path = Path.Combine(Sandbox, "journal-scroll.log");
            File.WriteAllText(path, new string('w', 3000) + "\n" + JournalLines("a", 400));
            using (var form = new QuietForm())
            {
                form.StartPosition = System.Windows.Forms.FormStartPosition.Manual;
                form.Location = new System.Drawing.Point(-3000, -3000);
                form.Size = new System.Drawing.Size(600, 400);
                form.ShowInTaskbar = false;
                var box = new System.Windows.Forms.TextBox
                {
                    Multiline = true, ReadOnly = true, WordWrap = false,
                    ScrollBars = System.Windows.Forms.ScrollBars.Both, Dock = System.Windows.Forms.DockStyle.Fill
                };
                form.Controls.Add(box);
                var source = new JournalSource(path, box);
                form.Show();
                source.Refresh(true, 1 << 20);
                System.Windows.Forms.Application.DoEvents();

                True(JournalAppendShows(source, path, "b"), "a journal at the end follows new lines");

                SendMessage(box.Handle, 0x115, (IntPtr)6, IntPtr.Zero);
                True(!JournalAppendShows(source, path, "c"), "a journal scrolled up keeps its place");
                SendMessage(box.Handle, 0x115, (IntPtr)7, IntPtr.Zero);
                True(JournalTickShows(source, "c"), "back at the bottom it catches up");

                box.Select(box.TextLength - 5, 5);
                True(!JournalAppendShows(source, path, "d"), "a selection at the end is not wiped");
                box.Select(box.TextLength, 0);
                True(JournalTickShows(source, "d"), "without the selection it catches up");

                SendMessage(box.Handle, 0x114, (IntPtr)7, IntPtr.Zero);
                True(!JournalAppendShows(source, path, "e"), "a journal scrolled right keeps its place");
                SendMessage(box.Handle, 0x114, (IntPtr)6, IntPtr.Zero);
                True(JournalTickShows(source, "e"), "back at the left edge it catches up");

                box.Hide();
                True(JournalAppendShows(source, path, "f"), "a hidden tab at the end takes new lines");
                box.Show();
                source.Shown();
                System.Windows.Forms.Application.DoEvents();
                True(SendMessage(box.Handle, 0xCE, IntPtr.Zero, IntPtr.Zero).ToInt32() > 0, "a shown tab opens at the end");

                SendMessage(box.Handle, 0x115, (IntPtr)6, IntPtr.Zero);
                source.Leaving();
                box.Hide();
                True(!JournalAppendShows(source, path, "g"), "a tab left scrolled up keeps its place while hidden");
                box.Show();
                SendMessage(box.Handle, 0x115, (IntPtr)7, IntPtr.Zero);
                True(JournalTickShows(source, "g"), "back at the bottom after the hidden tab it catches up");

                File.AppendAllText(path, new string('z', 3000));
                source.Refresh(false, 1 << 20);
                System.Windows.Forms.Application.DoEvents();
                True(JournalAppendShows(source, path, "h"), "a last line longer than 1024 characters keeps the journal at the end");
            }
        }

        private static string JournalLines(string tag, int count)
        {
            var text = new System.Text.StringBuilder();
            for (int i = 0; i < count; i++) text.Append(tag + " line " + i + "\n");
            return text.ToString();
        }

        private static bool JournalAppendShows(JournalSource source, string path, string tag)
        {
            System.Windows.Forms.Application.DoEvents();
            File.AppendAllText(path, JournalLines(tag, 3));
            return JournalTickShows(source, tag);
        }

        private static bool JournalTickShows(JournalSource source, string tag)
        {
            source.Refresh(false, 1 << 20);
            System.Windows.Forms.Application.DoEvents();
            return source.Box.Text.TrimEnd().EndsWith(tag + " line 2");
        }

        private static void Run(string name, Action test)
        {
            try
            {
                test();
                passed++;
            }
            catch (Exception error)
            {
                failed++;
                Console.WriteLine("FAILED " + name + ": " + error.Message);
            }
        }

        private static void Equal<T>(T expected, T actual, string what)
        {
            if (!EqualityComparer<T>.Default.Equals(expected, actual))
            {
                throw new InvalidOperationException(what + ": expected <" + expected + ">, got <" + actual + ">");
            }
        }

        private static void True(bool condition, string what)
        {
            if (!condition) throw new InvalidOperationException(what);
        }

        private static void Throws<T>(Action action, string what) where T : Exception
        {
            try
            {
                action();
            }
            catch (T)
            {
                return;
            }
            throw new InvalidOperationException(what + ": no " + typeof(T).Name);
        }

        private static void RestartDelaysGrowAndCap()
        {
            var policy = new RestartPolicy();
            var seconds = new List<int>();
            for (int i = 0; i < 7; i++) seconds.Add((int)policy.NextDelay(1, TimeSpan.FromSeconds(3)).TotalSeconds);
            Equal("2,5,10,30,60,60,60", string.Join(",", seconds), "delays");
        }

        private static void RestartResetsAfterStableRun()
        {
            var policy = new RestartPolicy();
            policy.NextDelay(1, TimeSpan.Zero);
            policy.NextDelay(1, TimeSpan.Zero);
            Equal(2, (int)policy.NextDelay(1, TimeSpan.FromMinutes(5)).TotalSeconds, "delay after stable run");
        }

        private static void BusyPortPolicy()
        {
            var policy = new RestartPolicy();
            Equal(30, (int)policy.NextDelay(RestartPolicy.ExitPortBusy, TimeSpan.Zero).TotalSeconds, "busy delay");
            Equal(0, policy.Failures, "busy port is not a failure");
            Equal(EngineState.PortBusy, RestartPolicy.StateAfterExit(3), "state 3");
            Equal(EngineState.Crashed, RestartPolicy.StateAfterExit(1), "state 1");
            Equal(EngineState.Starting, RestartPolicy.StateAfterExit(1073807364), "state logoff");
            Equal(EngineState.Starting, RestartPolicy.StateAfterExit(-1073741510), "state ctrl-c");
            Equal(EngineState.Starting, RestartPolicy.StateAfterExit(0), "state 0");
            Equal("port busy", RestartPolicy.ExitMeaning(3), "meaning 3");
            Equal("ended from outside", RestartPolicy.ExitMeaning(1073807364), "meaning killed");
            Equal(null, RestartPolicy.ExitMeaning(77), "meaning unknown");
        }

        private static void SettingsParse()
        {
            EngineSettings parsed = EngineSettings.Parse("{\"proxy_port\": 9000, \"api_port\": 9001, \"verify_upstream\": false}");
            Equal(9000, parsed.ProxyPort, "proxy");
            Equal(9001, parsed.ApiPort, "api");
            Equal(false, parsed.VerifyUpstream, "verify");
            Equal(false, parsed.YieldToCharles, "yield to charles off by default");
            Equal(true, EngineSettings.Parse("{\"yield_to_charles\": true}").YieldToCharles, "yield to charles on");
            Equal(false, EngineSettings.Parse("{\"yield_to_charles\": 1}").YieldToCharles, "yield to charles not bool");
            EngineSettings broken = EngineSettings.Parse("{broken");
            Equal(EngineSettings.DefaultProxyPort, broken.ProxyPort, "broken proxy");
            EngineSettings low = EngineSettings.Parse("{\"proxy_port\": 80, \"api_port\": \"x\"}");
            Equal(EngineSettings.DefaultProxyPort, low.ProxyPort, "low port");
            Equal(EngineSettings.DefaultApiPort, low.ApiPort, "string port");
            EngineSettings same = EngineSettings.Parse("{\"proxy_port\": 9000, \"api_port\": 9000}");
            True(same.ProxyPort != same.ApiPort, "same ports replaced");
            Equal(EngineSettings.DefaultApiPort, EngineSettings.Parse(null).ApiPort, "null json");
            True(parsed.Parsed && low.Parsed, "object read from file");
            True(!broken.Parsed && !EngineSettings.Parse(null).Parsed && !EngineSettings.Parse("null").Parsed && !EngineSettings.Parse("[1]").Parsed,
                "missing or broken file is not parsed");
        }

        private static void SettingsKeepUnknownKeys()
        {
            EngineSettings parsed = EngineSettings.Parse("{\"max_flows\": 777, \"proxy_port\": 9000}");
            parsed.ProxyPort = 9100;
            EngineSettings round = EngineSettings.Parse(parsed.ToJson());
            Equal(9100, round.ProxyPort, "proxy");
            parsed.YieldToCharles = true;
            Equal(true, EngineSettings.Parse(parsed.ToJson()).YieldToCharles, "yield to charles saved");
            True(parsed.ToJson().Contains("\"max_flows\":777"), "unknown key kept: " + parsed.ToJson());
        }

        private static void SettingsValidation()
        {
            Equal<string>(null, EngineSettings.Validate(8890, 8891), "valid");
            True(EngineSettings.Validate(8890, 8890) != null, "same");
            True(EngineSettings.Validate(80, 8891) != null, "low");
        }

        private static void EngineStatusParse()
        {
            EngineStatus status = EngineStatus.Parse("{\"version\":\"0.1\",\"flows\":12,\"proxy\":{\"host\":\"127.0.0.1\",\"port\":8890,\"running\":true}}");
            Equal(12, status.Flows, "flows");
            Equal(true, status.ProxyRunning, "running");
            Equal<EngineStatus>(null, EngineStatus.Parse("nope"), "garbage");
            EngineStatus counted = EngineStatus.Parse("{\"rules\":{\"total\":3,\"enabled\":2,\"active\":1},\"tool_calls\":{\"list_flows\":4,\"get_flow\":\"x\"}}");
            Equal(3, counted.Rules, "rules total");
            Equal(2, counted.RulesEnabled, "rules enabled");
            Equal(1, counted.ToolCalls.Count, "only numeric tool calls");
            Equal(4, counted.ToolCalls["list_flows"], "list_flows calls");
            Equal(0, status.ToolCalls.Count, "no tool calls field");
            Equal<string>(null, status.Paused, "not paused");
            Equal(true, EngineStatus.Parse("{\"device_wifi\":{\"firewall\":\"missing\"}}").WifiNeedsPermission, "no firewall rule");
            Equal(true, EngineStatus.Parse("{\"device_wifi\":{\"firewall\":\"declined\"}}").WifiNeedsPermission, "firewall prompt declined");
            foreach (string state in new[] { "\"allowed\"", "\"blocked\"", "null" })
            {
                Equal(false, EngineStatus.Parse("{\"device_wifi\":{\"firewall\":" + state + "}}").WifiNeedsPermission, "firewall " + state);
            }
            Equal(false, EngineStatus.Parse("{}").WifiNeedsPermission, "status without wifi");
            Equal("charles", EngineStatus.Parse("{\"proxy\":{\"running\":false,\"paused\":\"charles\"}}").Paused, "paused for charles");
            Equal<string>(null, EngineStatus.Parse("{\"proxy\":{\"running\":true,\"paused\":null}}").Paused, "paused null");
        }

        private static void ToolCallUsageDelta()
        {
            var usage = new ToolCallUsage();
            Dictionary<string, int> first = usage.Delta(new Dictionary<string, int> { { "list_flows", 3 }, { "Bad-Name", 5 }, { "get_flow", 0 } });
            Equal(1, first.Count, "first snapshot keeps only valid names with calls");
            Equal(3, first["mcp.list_flows"], "first snapshot counts everything");
            Dictionary<string, int> second = usage.Delta(new Dictionary<string, int> { { "list_flows", 5 }, { "get_flow", 2 } });
            Equal(2, second["mcp.list_flows"], "growth is a difference");
            Equal(2, second["mcp.get_flow"], "new tool counted whole");
            Dictionary<string, int> restarted = usage.Delta(new Dictionary<string, int> { { "list_flows", 1 } });
            Equal(1, restarted["mcp.list_flows"], "engine restart counts current value");
            Equal(0, usage.Delta(new Dictionary<string, int> { { "list_flows", 1 } }).Count, "no change, no events");
            Equal(0, usage.Delta(new Dictionary<string, int> { { "list_flows", 1 }, { "get_flow", -1 }, { new string('a', 45), 1 } }).Count, "negative and long names skipped");
            usage.Reset();
            Equal(1, usage.Delta(new Dictionary<string, int> { { "list_flows", 1 } })["mcp.list_flows"], "reset starts over");
        }

        private static void ToolCallUsageGeneration()
        {
            var usage = new ToolCallUsage();
            int requested = usage.Generation;
            True(usage.IsCurrent(requested), "status of the running engine is current");
            usage.Reset();
            True(!usage.IsCurrent(requested), "status requested before launch is stale");
            True(usage.IsCurrent(usage.Generation), "status of the new engine is current");
        }

        private static void LastCrashExtracted()
        {
            string log = "2026-10-15 10:00:00  INFO  x: start\n2026-10-15 10:00:01  CRITICAL agentproxy: CRASH: Traceback\n  File x\nValueError: boom\n";
            string crash = EngineLogTail.LastCrash(log);
            True(crash.StartsWith("2026-10-15 10:00:01"), "starts at crash line: " + crash);
            True(crash.EndsWith("ValueError: boom"), "ends with error");
            Equal<string>(null, EngineLogTail.LastCrash("all good"), "no crash");
        }

        private const string Digest = "a3f1c0ffee00a3f1c0ffee00a3f1c0ffee00a3f1c0ffee00a3f1c0ffee00abcd";

        private static string ReleaseJson(bool withDigest, string assetName)
        {
            return "{\"tag_name\":\"v0.2\",\"assets\":[{\"name\":\"notes.txt\",\"size\":5,\"digest\":\"sha256:" + new string('b', 64) + "\",\"browser_download_url\":\"https://x/notes.txt\"},"
                + "{\"url\":\"u\",\"name\":\"" + assetName + "\",\"uploader\":{\"login\":\"a\"},\"size\":123456,"
                + (withDigest ? "\"digest\":\"sha256:" + Digest.ToUpperInvariant() + "\"," : "")
                + "\"download_count\":0,\"browser_download_url\":\"https://github.com/aokazantsev/AgentProxy/releases/download/v0.2/" + assetName + "\"}]}";
        }

        private static void ReleaseWithDigest()
        {
            UpdateRelease release = UpdateChecker.ParseLatest(ReleaseJson(true, "AgentProxySetup.exe"));
            Equal("0.2", release.VersionText, "version");
            Equal(123456L, release.Size, "size");
            Equal(Digest, release.Sha256, "digest lowercased");
            True(release.DownloadUrl.EndsWith("/AgentProxySetup.exe"), "url");
        }

        private static void ReleaseWithoutDigest()
        {
            UpdateRelease release = UpdateChecker.ParseLatest(ReleaseJson(false, "AgentProxySetup.exe"));
            Equal<string>(null, release.Sha256, "no digest, other asset digest not taken");
            Equal(123456L, release.Size, "size");
        }

        private static void ReleaseWithoutAsset()
        {
            Throws<InvalidDataException>(() => UpdateChecker.ParseLatest(ReleaseJson(true, "OtherSetup.exe")), "missing asset");
            Throws<InvalidDataException>(() => UpdateChecker.ParseLatest("{}"), "missing tag");
        }

        private static void HttpErrorsAreLoggedWithCode()
        {
            int port = FreePort();
            var listener = new System.Net.HttpListener();
            listener.Prefixes.Add("http://127.0.0.1:" + port + "/");
            listener.Start();
            try
            {
                listener.BeginGetContext(result =>
                {
                    System.Net.HttpListenerContext context = listener.EndGetContext(result);
                    context.Response.StatusCode = 503;
                    context.Response.Close();
                }, null);
                Exception caught = null;
                try
                {
                    var request = (System.Net.HttpWebRequest)System.Net.WebRequest.Create("http://127.0.0.1:" + port + "/releases/latest");
                    request.Proxy = null;
                    using (request.GetResponse())
                    {
                    }
                }
                catch (System.Net.WebException error)
                {
                    caught = error;
                }
                True(caught != null, "request failed");
                Equal("network error ProtocolError, HTTP 503", UpdateChecker.DescribeForLog(caught), "logged");
            }
            finally
            {
                listener.Stop();
            }
        }

        private static void StopKillsEveryCopy()
        {
            string name = "AgentProxyStopTest" + Guid.NewGuid().ToString("N").Substring(0, 8);
            string folder = Path.Combine(Path.GetTempPath(), name);
            Directory.CreateDirectory(folder);
            string exe = Path.Combine(folder, name + ".exe");
            File.Copy(Path.Combine(Environment.SystemDirectory, "PING.EXE"), exe);
            try
            {
                True(RunningApp.Stop(name), "nothing to stop");
                for (int i = 0; i < 2; i++)
                {
                    var info = new System.Diagnostics.ProcessStartInfo(exe, "-n 60 127.0.0.1");
                    info.UseShellExecute = false;
                    info.CreateNoWindow = true;
                    System.Diagnostics.Process.Start(info).Dispose();
                }
                Equal(2, System.Diagnostics.Process.GetProcessesByName(name).Length, "two copies running");
                True(RunningApp.Stop(name), "stopped");
                Equal(0, System.Diagnostics.Process.GetProcessesByName(name).Length, "no copies left");
            }
            finally
            {
                foreach (System.Diagnostics.Process left in System.Diagnostics.Process.GetProcessesByName(name))
                {
                    using (left)
                    {
                        left.Kill();
                        left.WaitForExit(5000);
                    }
                }
                Directory.Delete(folder, true);
            }
        }

        private static void KillStopsAndToleratesExited()
        {
            MethodInfo kill = typeof(RunningApp).GetMethod("Kill", BindingFlags.Static | BindingFlags.NonPublic);
            var info = new System.Diagnostics.ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "PING.EXE"), "-n 60 127.0.0.1");
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            using (System.Diagnostics.Process child = System.Diagnostics.Process.Start(info))
            {
                try
                {
                    True((bool)kill.Invoke(null, new object[] { child }), "live process stopped");
                    True(child.HasExited, "exited when Kill returns");
                    True((bool)kill.Invoke(null, new object[] { child }), "already exited counts as stopped");
                }
                finally
                {
                    if (!child.HasExited) child.Kill();
                }
            }
        }

        private static void ReadOnlyCleanupOfAJunctionRoot()
        {
            string root = Path.Combine(Path.GetTempPath(), "AgentProxyJunctionRoot-" + Guid.NewGuid().ToString("N"));
            string outside = root + "-outside";
            Directory.CreateDirectory(root);
            Directory.CreateDirectory(outside);
            string foreign = Path.Combine(outside, "keep.txt");
            File.WriteAllText(foreign, "x");
            File.SetAttributes(foreign, FileAttributes.ReadOnly);
            string link = Path.Combine(root, "link");
            var info = new System.Diagnostics.ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "cmd.exe"), "/c mklink /J \"" + link + "\" \"" + outside + "\"");
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            using (System.Diagnostics.Process mklink = System.Diagnostics.Process.Start(info)) mklink.WaitForExit();
            File.SetAttributes(link, File.GetAttributes(link) | FileAttributes.ReadOnly);
            try
            {
                FolderRemoval.DeleteContentsExcept(root, AppIdentity.UninstallerName);
                True(File.Exists(foreign), "foreign file kept");
                True((File.GetAttributes(foreign) & FileAttributes.ReadOnly) != 0, "foreign file stays read-only");
            }
            finally
            {
                if (Directory.Exists(link))
                {
                    File.SetAttributes(link, FileAttributes.Directory | FileAttributes.ReparsePoint);
                    Directory.Delete(link);
                }
                File.SetAttributes(foreign, FileAttributes.Normal);
                Directory.Delete(outside, true);
                Directory.Delete(root, true);
            }
        }

        private static void NetworkErrorsAreLoggedWithoutAddresses()
        {
            var inner = new System.Net.Sockets.SocketException(10061);
            var proxy = new System.Net.WebException("The proxy name could not be resolved: 'corp-proxy.example.com'", inner, System.Net.WebExceptionStatus.ProxyNameResolutionFailure, null);
            string logged = UpdateChecker.DescribeForLog(proxy);
            Equal("network error ProxyNameResolutionFailure", logged, "network error");
            True(logged.IndexOf("corp-proxy", StringComparison.Ordinal) < 0, "proxy name hidden");
            True(UpdateChecker.DescribeForLog(new InvalidDataException("no tag")).Contains("InvalidDataException: no tag"), "other errors keep type and text");
        }

        private static void InstallerPathInOwnFolder()
        {
            Equal(@"C:\D\AgentProxy-0.2\AgentProxySetup.exe", UpdateChecker.InstallerPath(@"C:\D", "0.2"), "path");
        }

        private static void InstallStartedText()
        {
            True(UpdateForm.InstallStartedText("/silent /notify").StartsWith("Устанавливаю"), "silent setup");
            True(UpdateForm.InstallStartedText("").Contains("«Установить»"), "setup window");
        }

        private static void Sha256OfFile()
        {
            string path = Path.GetTempFileName();
            File.WriteAllText(path, "abc");
            try
            {
                Equal("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", UpdateChecker.Sha256Of(path), "sha256");
            }
            finally
            {
                File.Delete(path);
            }
        }

        private static List<SetupOption> Options()
        {
            return new List<SetupOption>
            {
                new SetupOption { Key = "claude", Checked = true },
                new SetupOption { Key = "crashReports", Checked = false },
                new SetupOption { Key = "locked", Checked = true, Enabled = false }
            };
        }

        private static void SilentDefaults()
        {
            InstallRequest request = SilentSetup.Parse(new[] { "/silent" }, Options(), @"C:\Target", true);
            Equal(@"C:\Target", request.TargetDirectory, "dir");
            Equal(true, request.EnablesAutostart, "autostart");
            Equal(true, request.Has("claude"), "claude");
            Equal(false, request.Has("crashReports"), "crash");
            Equal(false, request.Has("locked"), "disabled option");
        }

        private static void SilentOverrides()
        {
            InstallRequest request = SilentSetup.Parse(new[] { "/silent", "/dir=\"D:\\Apps\\AP\"", "/noautostart", "/option:claude=0", "/OPTION:crashReports=1" },
                Options(), @"C:\Target", true);
            Equal(@"D:\Apps\AP", request.TargetDirectory, "dir");
            Equal(false, request.EnablesAutostart, "autostart");
            Equal(false, request.Has("claude"), "claude off");
            Equal(true, request.Has("crashReports"), "crash on");
        }

        private static int FreePort()
        {
            var listener = new System.Net.Sockets.TcpListener(System.Net.IPAddress.Loopback, 0);
            listener.Start();
            int port = ((System.Net.IPEndPoint)listener.LocalEndpoint).Port;
            listener.Stop();
            return port;
        }

        private static void OpencodeCleanerRemovesOnlyOurs()
        {
            string root = Path.Combine(Path.GetTempPath(), "AgentProxyOpencodeCleaner-" + Guid.NewGuid().ToString("N"));
            string skill = Path.Combine(root, "skills", "agentproxy");
            Directory.CreateDirectory(skill);
            File.WriteAllText(Path.Combine(skill, "SKILL.md"), "x");
            File.WriteAllText(Path.Combine(skill, "rules.md"), "x");
            string config = Path.Combine(root, "opencode.json");
            const string user = "{\n  \"model\": \"x\",\n  \"mcp\": {\n    \"servers\": {\n      \"other\": { \"type\": \"remote\" },\n      \"agentproxy\": { \"type\": \"remote\", \"url\": \"http://127.0.0.1:8891/mcp\" }\n    }\n  }\n}\n";
            File.WriteAllText(config, user);
            string oursOnly = Path.Combine(root, "ours");
            Directory.CreateDirectory(oursOnly);
            File.WriteAllText(Path.Combine(oursOnly, "opencode.json"), "{\"mcp\":{\"servers\":{\"agentproxy\":{\"type\":\"remote\"}}}}");
            string preexisting = Path.Combine(root, "preexisting");
            Directory.CreateDirectory(preexisting);
            File.WriteAllText(Path.Combine(preexisting, "opencode.json"), "{\"mcp\":{\"servers\":{\"agentproxy\":{\"type\":\"remote\"}}}}");
            try
            {
                Equal<string>(null, new OpencodeConfigCleaner(root).Clean(), "no problems");
                True(!Directory.Exists(skill), "skill removed");
                string kept = File.ReadAllText(config);
                True(kept.Contains("\"model\": \"x\"") && kept.Contains("\"other\"") && !kept.Contains("agentproxy"), "ours removed, foreign kept");
                Equal<string>(null, new OpencodeConfigCleaner(oursOnly, true).Clean(), "ours only");
                True(!File.Exists(Path.Combine(oursOnly, "opencode.json")), "file we created removed");
                Equal<string>(null, new OpencodeConfigCleaner(preexisting, false).Clean(), "preexisting empty file");
                True(File.Exists(Path.Combine(preexisting, "opencode.json")), "file we did not create kept");
                Equal<string>(null, new OpencodeConfigCleaner(Path.Combine(root, "absent")).Clean(), "absent dir");
                string keptDir = Path.Combine(root, "kept");
                string keptSkill = Path.Combine(keptDir, "skills", "agentproxy");
                Directory.CreateDirectory(keptSkill);
                File.WriteAllText(Path.Combine(keptSkill, "SKILL.md"), "x");
                File.WriteAllText(Path.Combine(keptSkill, "notes.md"), "mine");
                Equal<string>(null, new OpencodeConfigCleaner(keptDir).Clean(), "foreign file");
                True(File.Exists(Path.Combine(keptSkill, "notes.md")) && !File.Exists(Path.Combine(keptSkill, "SKILL.md")), "foreign file kept");
                string state = Path.Combine(root, "state.json");
                File.WriteAllText(state, "{\n  \"version\": \"1.9\",\n  \"config_dir\": \"C:\\\\Users\\\\\\u0430\\\\.config\\\\opencode\"\n}\n");
                Equal("C:\\Users\\\u0430\\.config\\opencode", OpencodeConfigCleaner.RecordedDirectory(state), "recorded dir");
                Equal<string>(null, OpencodeConfigCleaner.RecordedDirectory(Path.Combine(root, "none.json")), "no state");
                string remembered = Path.Combine(root, "remembered");
                string configured = Path.Combine(root, "configured");
                foreach (string home in new[] { remembered, configured })
                {
                    Directory.CreateDirectory(Path.Combine(home, "skills", "agentproxy"));
                    File.WriteAllText(Path.Combine(home, "skills", "agentproxy", "SKILL.md"), "x");
                }
                File.WriteAllText(state, "{\"config_dir\": \"" + remembered.Replace("\\", "\\\\") + "\"}");
                string saved = Environment.GetEnvironmentVariable("OPENCODE_CONFIG_DIR");
                string savedXdg = Environment.GetEnvironmentVariable("XDG_CONFIG_HOME");
                Environment.SetEnvironmentVariable("OPENCODE_CONFIG_DIR", configured);
                try
                {
                    Equal<string>(null, OpencodeConfigCleaner.ForCurrentUser(state).Clean(), "remembered dir cleaned");
                    True(!Directory.Exists(Path.Combine(remembered, "skills", "agentproxy")), "remembered skill removed");
                    True(Directory.Exists(Path.Combine(configured, "skills", "agentproxy")), "configured dir untouched");
                    Equal<string>(null, OpencodeConfigCleaner.ForCurrentUser(Path.Combine(root, "none.json")).Clean(), "configured dir cleaned");
                    True(!Directory.Exists(Path.Combine(configured, "skills", "agentproxy")), "configured skill removed");
                    Environment.SetEnvironmentVariable("OPENCODE_CONFIG_DIR", null);
                    Environment.SetEnvironmentVariable("XDG_CONFIG_HOME", "C:\\bad|<dir");
                    True(OpencodeConfigCleaner.ForCurrentUser(Path.Combine(root, "none.json")) == null, "invalid XDG gives no cleaner");
                    Equal<string>(null, (string)typeof(SetupProfile).GetMethod("OpencodeConfigDir", BindingFlags.NonPublic | BindingFlags.Static).Invoke(null, null), "invalid XDG: setup finds no OpenCode");
                    Equal<string>(null, (string)typeof(TrayApplication).GetMethod("OpencodeConfigDir", BindingFlags.NonPublic | BindingFlags.Static).Invoke(null, null), "invalid XDG: tray finds no OpenCode");
                    Environment.SetEnvironmentVariable("XDG_CONFIG_HOME", Path.Combine(root, "xdg"));
                    True(OpencodeConfigCleaner.ForCurrentUser(Path.Combine(root, "none.json")) != null, "valid XDG gives cleaner");
                    Equal(Path.Combine(root, "xdg", "opencode"), (string)typeof(SetupProfile).GetMethod("OpencodeConfigDir", BindingFlags.NonPublic | BindingFlags.Static).Invoke(null, null), "valid XDG: setup dir");
                }
                finally
                {
                    Environment.SetEnvironmentVariable("OPENCODE_CONFIG_DIR", saved);
                    Environment.SetEnvironmentVariable("XDG_CONFIG_HOME", savedXdg);
                }
            }
            finally
            {
                Directory.Delete(root, true);
            }
        }

        private static void EngineStartsWithTrayStartInfo()
        {
            string data = Path.Combine(Path.GetTempPath(), "AgentProxyTest-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(data);
            int apiPort = FreePort();
            File.WriteAllText(Path.Combine(data, "settings.json"), "{\"proxy_port\": " + FreePort() + ", \"api_port\": " + apiPort + "}");
            System.Diagnostics.ProcessStartInfo info = EngineSupervisor.EngineStartInfo(Environment.CurrentDirectory,
                System.Diagnostics.Process.GetCurrentProcess().Id);
            info.EnvironmentVariables["AGENTPROXY_DATA_DIR"] = data;
            using (System.Diagnostics.Process engine = System.Diagnostics.Process.Start(info))
            {
                engine.ErrorDataReceived += (sender, e) => { };
                engine.BeginErrorReadLine();
                try
                {
                    EngineStatus status = null;
                    DateTime deadline = DateTime.UtcNow.AddSeconds(60);
                    while (DateTime.UtcNow < deadline && (status == null || !status.ProxyRunning) && !engine.HasExited)
                    {
                        System.Threading.Thread.Sleep(500);
                        status = EngineStatus.Fetch(apiPort);
                    }
                    True(status != null && status.ProxyRunning, "engine reported running proxy");
                    string runtimeFile = Path.Combine(data, "engine-runtime.json");
                    True(EngineRuntimeInfo.RequestShutdown(apiPort, runtimeFile), "shutdown accepted");
                    True(engine.WaitForExit(20000), "engine exited after shutdown");
                    Equal(0, engine.ExitCode, "exit code");
                    True(!File.Exists(runtimeFile), "runtime file removed");
                }
                finally
                {
                    if (!engine.HasExited) engine.Kill();
                    engine.WaitForExit(10000);
                }
            }
            try
            {
                Directory.Delete(data, true);
            }
            catch (IOException)
            {
            }
        }

        private static void ReadmeSilentCommands()
        {
            List<SetupOption> options = SetupProfile.Options();
            InstallRequest plain = SilentSetup.Parse(CommandLine.Normalize(new[] { "--silent" }), options, @"C:\T", true);
            True(plain.TargetDirectory == @"C:\T", "default dir");
            InstallRequest custom = SilentSetup.Parse(CommandLine.Normalize(new[] { "--silent", "--noautostart", @"--dir=D:\AP",
                "--option:claude=0", "--option:crashReports=1", "/notify" }), options, @"C:\T", true);
            Equal(false, custom.Has(SetupProfile.ClaudeKey), "claude off");
            Equal(true, custom.Has(CrashReportConsent.OptionKey), "crash reports on");
            Equal(false, custom.EnablesAutostart, "autostart off");
            Equal(@"D:\AP", custom.TargetDirectory, "dir");
        }

        private static void DownloadVerification()
        {
            string path = Path.GetTempFileName();
            try
            {
                File.WriteAllText(path, "abc");
                const string abcHash = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
                UpdateChecker.Verify(path, new UpdateRelease("0.2", "u", 3, abcHash));
                UpdateChecker.Verify(path, new UpdateRelease("0.2", "u", 3, null));
                True(File.Exists(path), "accepted file kept");
                Throws<IOException>(() => UpdateChecker.Verify(path, new UpdateRelease("0.2", "u", 3, new string('0', 64))), "hash mismatch");
                True(!File.Exists(path), "rejected file deleted");
                File.WriteAllText(path, "abc");
                Throws<IOException>(() => UpdateChecker.Verify(path, new UpdateRelease("0.2", "u", 4, abcHash)), "size mismatch");
                True(!File.Exists(path), "short file deleted");
            }
            finally
            {
                if (File.Exists(path)) File.Delete(path);
            }
        }

        private static void PreviousLocation()
        {
            Equal(false, SetupProfile.IsDifferentLocation(@"C:\Apps\AgentProxy", @"c:\apps\agentproxy\"), "case and slash");
            Equal(false, SetupProfile.IsDifferentLocation("C:/Apps/AgentProxy", @"C:\Apps\AgentProxy"), "forward slashes");
            Equal(true, SetupProfile.IsDifferentLocation(@"C:\Apps\AgentProxy", @"D:\AgentProxy"), "other drive");
            Equal(true, SetupProfile.IsDifferentLocation(@"C:\Apps\AgentProxy", @"C:\Apps\AgentProxy2"), "prefix only");
        }

        private static void NestedLocations()
        {
            Equal(true, SetupProfile.IsNested(@"D:\Tools", @"D:\Tools\AgentProxy"), "target inside previous");
            Equal(true, SetupProfile.IsNested(@"D:\Tools\AgentProxy\", @"d:\tools"), "previous inside target");
            Equal(true, SetupProfile.IsNested(@"D:\Tools", @"D:\Tools"), "same folder");
            Equal(false, SetupProfile.IsNested(@"D:\Tools", @"D:\Tools2\AgentProxy"), "prefix only");
            Equal(false, SetupProfile.IsNested(@"C:\Apps\AgentProxy", @"D:\AgentProxy"), "other drive");
        }

        private static void TargetOverlappingDataFolder()
        {
            True(InstallTarget.Validate(Path.Combine(AppIdentity.DataDirectory, "program")) != null, "inside data folder");
            True(InstallTarget.Validate(AppIdentity.DataDirectory) != null, "data folder itself");
            string fresh = Path.Combine(Path.GetTempPath(), "AgentProxyTarget-" + Guid.NewGuid().ToString("N"));
            Equal<string>(null, InstallTarget.Validate(fresh), "new folder elsewhere");
        }

        private static void ContentsRemovedExceptUninstaller()
        {
            string root = Path.Combine(Path.GetTempPath(), "AgentProxyRemoval-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(Path.Combine(root, "runtime", "python"));
            File.WriteAllText(Path.Combine(root, "runtime", "python", "python.exe"), "x");
            File.WriteAllText(Path.Combine(root, "AgentProxy.exe"), "x");
            File.WriteAllText(Path.Combine(root, "UNINSTALL.EXE"), "x");
            try
            {
                Equal<string>(null, FolderRemoval.DeleteContentsExcept(root, AppIdentity.UninstallerName), "problem");
                string[] left = Directory.GetFileSystemEntries(root);
                Equal(1, left.Length, "entries left");
                Equal("UNINSTALL.EXE", Path.GetFileName(left[0]), "kept file");
                Equal<string>(null, FolderRemoval.DeleteContentsExcept(Path.Combine(root, "missing"), AppIdentity.UninstallerName), "missing folder");
                Equal<string>(null, FolderRemoval.Delete(Path.Combine(root, "missing"), null), "missing folder delete");
            }
            finally
            {
                Directory.Delete(root, true);
            }
        }

        private static void ReadOnlyFilesAreRemoved()
        {
            string root = Path.Combine(Path.GetTempPath(), "AgentProxyReadOnly-" + Guid.NewGuid().ToString("N"));
            string nested = Path.Combine(root, "data", "deep");
            Directory.CreateDirectory(nested);
            string nestedFile = Path.Combine(nested, "log.txt");
            string topFile = Path.Combine(root, "settings.txt");
            File.WriteAllText(nestedFile, "x");
            File.WriteAllText(topFile, "x");
            File.SetAttributes(nestedFile, FileAttributes.ReadOnly);
            File.SetAttributes(topFile, FileAttributes.ReadOnly);
            File.SetAttributes(nested, FileAttributes.Directory | FileAttributes.ReadOnly);
            try
            {
                Equal<string>(null, FolderRemoval.DeleteContentsExcept(root, AppIdentity.UninstallerName), "contents");
                Equal(0, Directory.GetFileSystemEntries(root).Length, "entries left");
                Directory.CreateDirectory(nested);
                File.WriteAllText(nestedFile, "x");
                File.SetAttributes(nested, FileAttributes.Directory | FileAttributes.ReadOnly);
                Equal<string>(null, FolderRemoval.Delete(root, null), "folder with a read-only subfolder");
                Equal(false, Directory.Exists(root), "folder exists");
            }
            finally
            {
                if (Directory.Exists(root))
                {
                    foreach (string path in Directory.GetFiles(root, "*", SearchOption.AllDirectories)) File.SetAttributes(path, FileAttributes.Normal);
                    foreach (string path in Directory.GetDirectories(root, "*", SearchOption.AllDirectories)) File.SetAttributes(path, FileAttributes.Directory);
                    Directory.Delete(root, true);
                }
            }
        }

        private static void InstallFolderRecognition()
        {
            string root = Path.Combine(Path.GetTempPath(), "AgentProxyFolder-" + Guid.NewGuid().ToString("N"));
            string repository = Path.Combine(root, "repository");
            Directory.CreateDirectory(Path.Combine(repository, "runtime", "python"));
            File.WriteAllText(Path.Combine(repository, AppIdentity.ExecutableName), "x");
            File.WriteAllText(Path.Combine(repository, AppIdentity.UninstallerName), "x");
            File.WriteAllText(Path.Combine(repository, "runtime", "python", "python.exe"), "x");
            try
            {
                Equal(false, InstallFolder.IsOurs(repository, null), "built repository is not an installation");
                Equal(false, InstallFolder.IsOurs(repository, Path.Combine(root, "other")), "registered elsewhere");
                Equal(true, InstallFolder.IsOurs(repository, repository.ToUpperInvariant() + "\\"), "registered here");
                Equal(false, InstallFolder.HoldsOnlyLeftovers(root), "foreign entries are not leftovers");
                InstallFolder.Mark(repository);
                Equal(true, InstallFolder.IsOurs(repository, null), "marked by the installer");
                Equal<string>(null, FolderRemoval.DeleteContentsExcept(repository, InstallFolder.LeftoverNames), "cleanup");
                Equal(true, InstallFolder.HoldsOnlyLeftovers(repository), "uninstaller and marker left");
                Equal(true, InstallFolder.IsOurs(repository, null), "half-removed installation is still ours");
                File.WriteAllText(Path.Combine(repository, "notes.txt"), "x");
                Equal(false, InstallFolder.HoldsOnlyLeftovers(repository), "foreign file");
                Equal(false, InstallFolder.HoldsOnlyLeftovers(Path.Combine(root, "missing")), "missing folder");
            }
            finally
            {
                Directory.Delete(root, true);
            }
        }

        private static void TargetRefusals()
        {
            string root = Path.Combine(Path.GetTempPath(), "AgentProxyRefuse-" + Guid.NewGuid().ToString("N"));
            string foreign = Path.Combine(root, "documents");
            string installed = Path.Combine(root, "installed");
            Directory.CreateDirectory(foreign);
            Directory.CreateDirectory(installed);
            File.WriteAllText(Path.Combine(foreign, "notes.txt"), "x");
            File.WriteAllText(Path.Combine(installed, AppIdentity.ExecutableName), "x");
            try
            {
                True(InstallTarget.Validate(foreign, null) != null, "foreign non-empty folder");
                string built = Path.Combine(root, "built");
                Directory.CreateDirectory(built);
                File.WriteAllText(Path.Combine(built, AppIdentity.ExecutableName), "x");
                True(InstallTarget.Validate(built, null) != null, "folder with a stray AgentProxy.exe");
                InstallFolder.Mark(built);
                Equal<string>(null, InstallTarget.Validate(built, null), "folder marked by the installer");
                string leftovers = Path.Combine(root, "leftovers");
                Directory.CreateDirectory(leftovers);
                File.WriteAllText(Path.Combine(leftovers, AppIdentity.UninstallerName), "x");
                Equal<string>(null, InstallTarget.Validate(leftovers, null), "uninstaller left by an older build");
                string fresh = Path.Combine(root, "fresh", "AgentProxy");
                InstallFolder.Mark(fresh);
                Equal(true, InstallFolder.IsOurs(fresh, null), "mark creates the folder before extraction");
                Equal<string>(null, InstallTarget.Validate(installed, installed), "same installation");
                True(InstallTarget.Validate(@"C:\", null) != null, "drive root");
                True(InstallTarget.Validate(Path.Combine(installed, "inner"), installed) != null, "inside previous installation");
                True(InstallTarget.Validate(root, installed) != null, "around previous installation");
                Equal<string>(null, InstallTarget.Validate(Path.Combine(root, "other"), installed), "next to previous installation");
            }
            finally
            {
                Directory.Delete(root, true);
            }
        }

        private static void TargetWithoutAccess()
        {
            string closed = Path.Combine(Sandbox, "closed-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(closed);
            var user = System.Security.Principal.WindowsIdentity.GetCurrent().User;
            var rule = new System.Security.AccessControl.FileSystemAccessRule(user, System.Security.AccessControl.FileSystemRights.ListDirectory, System.Security.AccessControl.AccessControlType.Deny);
            System.Security.AccessControl.DirectorySecurity security = Directory.GetAccessControl(closed);
            security.AddAccessRule(rule);
            Directory.SetAccessControl(closed, security);
            try
            {
                string problem = InstallTarget.Validate(closed, null);
                True(problem != null && problem.StartsWith("Нет доступа к папке"), "refusal names the access: " + problem);
            }
            finally
            {
                security.RemoveAccessRule(rule);
                Directory.SetAccessControl(closed, security);
                Directory.Delete(closed, true);
            }
        }

        private static void WithUninstallWorker(Action<System.Diagnostics.Process> check)
        {
            string folder = Path.Combine(Sandbox, "worker-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(folder);
            string exe = Path.Combine(folder, AppIdentity.Name + "Uninstall-" + Guid.NewGuid().ToString("N") + ".exe");
            File.Copy(Path.Combine(Environment.SystemDirectory, "PING.EXE"), exe);
            var info = new System.Diagnostics.ProcessStartInfo(exe, "-n 60 127.0.0.1");
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            using (System.Diagnostics.Process worker = System.Diagnostics.Process.Start(info))
            {
                try
                {
                    check(worker);
                }
                finally
                {
                    worker.Kill();
                    worker.WaitForExit(5000);
                }
            }
        }

        private static void UninstallInProgress()
        {
            Equal(false, RunningApp.IsUninstalling(), "nothing is being removed");
            WithUninstallWorker(worker =>
            {
                Equal(true, RunningApp.IsUninstalling(), "another uninstall");
                Equal(false, RunningApp.IsUninstalling(worker.Id), "own process does not count");
            });
        }

        private static void SecondUninstallRefused()
        {
            MethodInfo confirm = typeof(UninstallProgram).GetMethod("Confirm", BindingFlags.Static | BindingFlags.NonPublic);
            File.WriteAllText(UninstallLog.FilePath, "first uninstall" + Environment.NewLine);
            object code = null;
            WithUninstallWorker(worker =>
            {
                var second = new System.Threading.Thread(() => code = confirm.Invoke(null, new object[] { Sandbox, true }));
                second.IsBackground = true;
                second.Start();
                True(second.Join(10000), "refused at once");
            });
            Equal<object>(2, code, "exit code");
            string journal = File.ReadAllText(UninstallLog.FilePath);
            True(journal.StartsWith("first uninstall"), "journal of the first uninstall is kept");
            True(journal.Contains("uninstall refused: another uninstall is running"), "refusal is in the journal");
            Equal(false, UninstallLog.StepsSucceeded(), "refusal is not a success");
        }

        private static void OwnsRegistration()
        {
            string root = Path.Combine(Path.GetTempPath(), "AgentProxyOwner-" + Guid.NewGuid().ToString("N"));
            string current = Path.Combine(root, "current");
            Directory.CreateDirectory(current);
            File.WriteAllText(Path.Combine(current, AppIdentity.ExecutableName), "x");
            try
            {
                Equal(true, InstallFolder.OwnsRegistration(null, Path.Combine(root, "old")), "no registration");
                Equal(true, InstallFolder.OwnsRegistration(current, current.ToUpperInvariant() + "\\"), "same folder");
                Equal(false, InstallFolder.OwnsRegistration(current, Path.Combine(root, "old")), "registration of moved install");
                Equal(true, InstallFolder.OwnsRegistration(Path.Combine(root, "gone"), Path.Combine(root, "old")), "dead registration");
            }
            finally
            {
                Directory.Delete(root, true);
            }
        }

        private static void EngineCliClaudeRoundTrip()
        {
            string root = Path.Combine(Path.GetTempPath(), "AgentProxyCli-" + Guid.NewGuid().ToString("N"));
            string claudeDir = Path.Combine(root, "claude");
            string dataDir = Path.Combine(root, "data");
            Directory.CreateDirectory(claudeDir);
            Directory.CreateDirectory(dataDir);
            string previousClaude = Environment.GetEnvironmentVariable("CLAUDE_CONFIG_DIR");
            string previousData = Environment.GetEnvironmentVariable("AGENTPROXY_DATA_DIR");
            Environment.SetEnvironmentVariable("CLAUDE_CONFIG_DIR", claudeDir);
            Environment.SetEnvironmentVariable("AGENTPROXY_DATA_DIR", dataDir);
            try
            {
                string install = Environment.CurrentDirectory;
                True(EngineCli.Run(install, "claude install --no-cli").Succeeded, "install succeeded");
                EngineCliResult status = EngineCli.Run(install, "claude status");
                True(status.Succeeded, "status succeeded");
                Dictionary<string, object> json = status.Json();
                foreach (string key in new[] { "installed", "mcp", "skill", "hooks" })
                {
                    Equal(true, json != null && json.ContainsKey(key) && Equals(json[key], true), key);
                }
                True(EngineCli.Run(install, "claude uninstall --no-cli").Succeeded, "uninstall succeeded");
                Equal(false, Equals(EngineCli.Run(install, "claude status").Json()["installed"], true), "removed");
            }
            finally
            {
                Environment.SetEnvironmentVariable("CLAUDE_CONFIG_DIR", previousClaude);
                Environment.SetEnvironmentVariable("AGENTPROXY_DATA_DIR", previousData);
                Directory.Delete(root, true);
            }
        }

        private static void AutostartDefaultFollowsTheUpdateCondition()
        {
            string root = Path.Combine(Sandbox, "upd-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(root);
            Equal(true, InstallTarget.AutostartByDefault(null, () => false), "no registration is a new install");
            Equal(true, InstallTarget.AutostartByDefault(root, () => false), "dead registration is a new install");
            Equal(true, InstallTarget.AutostartByDefault(root, () => { throw new InvalidOperationException("queried"); }), "new install does not query autostart");
            File.WriteAllText(Path.Combine(root, AppIdentity.ExecutableName), "x");
            Equal(false, InstallTarget.AutostartByDefault(root, () => false), "update keeps autostart off");
            Equal(true, InstallTarget.AutostartByDefault(root, () => true), "update keeps autostart on");
        }

        private static void ExitDuringARestartWaitsForTheEngineToStop()
        {
            string missing = Path.Combine(Sandbox, "no-install-" + Guid.NewGuid().ToString("N"));
            var info = new System.Diagnostics.ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "PING.EXE"), "-n 60 127.0.0.1");
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            var child = System.Diagnostics.Process.Start(info);
            var watcher = System.Diagnostics.Process.GetProcessById(child.Id);
            try
            {
                using (var engine = new EngineSupervisor(missing))
                {
                    typeof(EngineSupervisor).GetField("process", BindingFlags.Instance | BindingFlags.NonPublic).SetValue(engine, child);
                    engine.Restart();
                    var clock = System.Diagnostics.Stopwatch.StartNew();
                    engine.Stop();
                    True(clock.ElapsedMilliseconds < 12000, "exit does not wait longer than the stop itself");
                    True(watcher.HasExited, "exit returns only after the engine stopped by a restart is gone");
                }
            }
            finally
            {
                if (!watcher.HasExited) watcher.Kill();
            }
        }

        private static void RestartStopsInTheBackgroundAndStartsOnce()
        {
            string missing = Path.Combine(Sandbox, "no-install-" + Guid.NewGuid().ToString("N"));
            File.WriteAllText(Path.Combine(Sandbox, "log.txt"), "");
            using (var engine = new EngineSupervisor(missing))
            {
                engine.Restart();
                engine.Restart();
                Equal(EngineState.Starting, engine.State, "restart answers at once without waiting for the stop");
                DateTime until = DateTime.UtcNow.AddSeconds(5);
                while (engine.State == EngineState.Starting && DateTime.UtcNow < until)
                {
                    System.Windows.Forms.Application.DoEvents();
                    System.Threading.Thread.Sleep(10);
                }
                Equal(EngineState.Crashed, engine.State, "start runs after the stop finished");
                for (int i = 0; i < 20; i++) { System.Windows.Forms.Application.DoEvents(); System.Threading.Thread.Sleep(10); }
                string log = File.ReadAllText(Path.Combine(Sandbox, "log.txt"));
                Equal(1, Regex.Matches(log, "engine missing").Count, "two quick restarts start the engine once");

                engine.Restart();
                engine.Stop();
                for (int i = 0; i < 50; i++) { System.Windows.Forms.Application.DoEvents(); System.Threading.Thread.Sleep(10); }
                Equal(EngineState.Stopped, engine.State, "exit during a restart does not start the engine again");
            }
        }

        private static void DeadRegistrationIsNotUpdate()
        {
            string root = Path.Combine(Path.GetTempPath(), "AgentProxyUpdate-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(root);
            try
            {
                Equal(false, InstallTarget.IsUpdate(null), "no registration");
                Equal(false, InstallTarget.IsUpdate(root), "registration without program");
                File.WriteAllText(Path.Combine(root, AppIdentity.ExecutableName), "x");
                Equal(true, InstallTarget.IsUpdate(root), "installed program");
            }
            finally
            {
                Directory.Delete(root, true);
            }
        }

        private static void ReleaseVersionsCompare()
        {
            Equal(UpdateChecker.ParseVersion("0.1"), UpdateChecker.ParseVersion("v0.1.0"), "same version with tag prefix");
            True(UpdateChecker.ParseVersion("0.10") > UpdateChecker.ParseVersion("0.9"), "0.10 after 0.9");
            True(UpdateChecker.ParseVersion("1.0") > UpdateChecker.ParseVersion("0.10"), "1.0 after 0.10");
        }

        private static void JsonWriterNumbersAndDates()
        {
            var serializer = new System.Web.Script.Serialization.JavaScriptSerializer();
            object parsed = serializer.DeserializeObject("{\"x\": 1.2345678901234567e-5, \"big\": 9007199254740993, \"n\": 3}");
            string written = JsonWriter.Write(parsed);
            object again = serializer.DeserializeObject(written);
            Equal(serializer.Serialize(parsed), serializer.Serialize(again), "numbers survive: " + written);
            object dated = serializer.DeserializeObject("{\"d\": \"\\/Date(0)\\/\"}");
            Throws<ArgumentException>(() => JsonWriter.Write(dated), "date refused");
        }

        private static void JsonWriterRoundTrip()
        {
            const string source = "{\"a\": [1, 2.5, true, null, \"т\\\"x\\\\\"], \"b\": {}, \"c\": []}";
            var serializer = new System.Web.Script.Serialization.JavaScriptSerializer();
            object parsed = serializer.DeserializeObject(source);
            string written = JsonWriter.Write(parsed);
            Equal(serializer.Serialize(parsed), serializer.Serialize(serializer.DeserializeObject(written)), "round trip");
            True(written.Contains("\"т\\\"x\\\\\""), "non-ascii kept, escapes kept: " + written);
        }

        private static void DshCleanerRemovesOnlyOurs()
        {
            string root = Path.Combine(Path.GetTempPath(), "AgentProxyDshCleaner-" + Guid.NewGuid().ToString("N"));
            string skill = Path.Combine(root, "skills", "agentproxy");
            Directory.CreateDirectory(skill);
            File.WriteAllText(Path.Combine(skill, "SKILL.md"), "x");
            string patch = Path.Combine(root, "cordis.patch.yml");
            const string user = "# mine\n- id: ui-chat\n  config:\n    transcriptView: standard\n";
            File.WriteAllText(patch, user + "# >>> AgentProxy: managed\n- insert:\n    - id: agentproxy-mcp\n# <<< AgentProxy\n");
            string onlyOurs = Path.Combine(root, "second");
            Directory.CreateDirectory(onlyOurs);
            File.WriteAllText(Path.Combine(onlyOurs, "cordis.patch.yml"), "# header\n# >>> AgentProxy\n- insert: []\n# <<< AgentProxy\n");
            string broken = Path.Combine(root, "third");
            Directory.CreateDirectory(broken);
            File.WriteAllText(Path.Combine(broken, "cordis.patch.yml"), "# <<< AgentProxy\n# >>> AgentProxy\n");
            try
            {
                Equal<string>(null, new DshConfigCleaner(root).Clean(), "no problems");
                True(!Directory.Exists(skill), "skill removed");
                Equal(user, File.ReadAllText(patch), "user entries kept");
                Equal<string>(null, new DshConfigCleaner(onlyOurs).Clean(), "only ours");
                Equal("# header\n[]\n", File.ReadAllText(Path.Combine(onlyOurs, "cordis.patch.yml")), "empty list left");
                True(new DshConfigCleaner(broken).Clean() != null, "broken marks reported");
                Equal("# <<< AgentProxy\n# >>> AgentProxy\n", File.ReadAllText(Path.Combine(broken, "cordis.patch.yml")), "broken untouched");
                Equal<string>(null, new DshConfigCleaner(Path.Combine(root, "absent")).Clean(), "absent home");
                string kept = Path.Combine(root, "kept");
                string keptSkill = Path.Combine(kept, "skills", "agentproxy");
                Directory.CreateDirectory(keptSkill);
                File.WriteAllText(Path.Combine(keptSkill, "SKILL.md"), "x");
                File.WriteAllText(Path.Combine(keptSkill, "notes.md"), "mine");
                Equal<string>(null, new DshConfigCleaner(kept).Clean(), "foreign file");
                True(File.Exists(Path.Combine(keptSkill, "notes.md")) && !File.Exists(Path.Combine(keptSkill, "SKILL.md")), "foreign file kept");
                string state = Path.Combine(root, "state.json");
                File.WriteAllText(state, "{\n  \"version\": \"1.8\",\n  \"dsh_home\": \"C:\\\\Users\\\\\\u0430\\\\.dsh\"\n}\n");
                Equal("C:\\Users\\\u0430\\.dsh", DshConfigCleaner.RecordedHome(state), "recorded home");
                Equal<string>(null, DshConfigCleaner.RecordedHome(Path.Combine(root, "none.json")), "no state");
                string remembered = Path.Combine(root, "remembered");
                string configured = Path.Combine(root, "configured");
                foreach (string home in new[] { remembered, configured })
                {
                    Directory.CreateDirectory(Path.Combine(home, "skills", "agentproxy"));
                    File.WriteAllText(Path.Combine(home, "skills", "agentproxy", "SKILL.md"), "x");
                }
                File.WriteAllText(state, "{\"dsh_home\": \"" + remembered.Replace("\\", "\\\\") + "\"}");
                string saved = Environment.GetEnvironmentVariable("DSH_HOME");
                Environment.SetEnvironmentVariable("DSH_HOME", configured);
                try
                {
                    Equal<string>(null, DshConfigCleaner.ForCurrentUser(state).Clean(), "remembered home cleaned");
                    True(!Directory.Exists(Path.Combine(remembered, "skills", "agentproxy")), "remembered skill removed");
                    True(Directory.Exists(Path.Combine(configured, "skills", "agentproxy")), "configured home untouched");
                    Equal<string>(null, DshConfigCleaner.ForCurrentUser(Path.Combine(root, "none.json")).Clean(), "configured home cleaned");
                    True(!Directory.Exists(Path.Combine(configured, "skills", "agentproxy")), "configured skill removed");
                }
                finally
                {
                    Environment.SetEnvironmentVariable("DSH_HOME", saved);
                }
            }
            finally
            {
                Directory.Delete(root, true);
            }
        }

        private static void CleanerRemovesOnlyOurs()
        {
            string root = Path.Combine(Path.GetTempPath(), "AgentProxyCleaner-" + Guid.NewGuid().ToString("N"));
            string claudeDir = Path.Combine(root, ".claude");
            Directory.CreateDirectory(Path.Combine(claudeDir, "skills", "agentproxy"));
            File.WriteAllText(Path.Combine(claudeDir, "skills", "agentproxy", "SKILL.md"), "x");
            File.WriteAllText(Path.Combine(claudeDir, "skills", "agentproxy", "rules.md"), "y");
            string otherClaude = Path.Combine(root, "other");
            Directory.CreateDirectory(Path.Combine(otherClaude, "skills", "agentproxy"));
            File.WriteAllText(Path.Combine(otherClaude, "skills", "agentproxy", "SKILL.md"), "x");
            File.WriteAllText(Path.Combine(otherClaude, "skills", "agentproxy", "notes.md"), "mine");
            File.WriteAllText(Path.Combine(claudeDir, "settings.json"),
                "{\"model\": \"opus\", \"hooks\": {\"SessionStart\": [{\"hooks\": [{\"type\": \"command\", \"command\": \"mine.py\"}]},"
                + " {\"hooks\": [{\"type\": \"command\", \"command\": \"C:/x/python.exe -I -m agentproxy.cli hook session-start\"}]}],"
                + " \"UserPromptSubmit\": [{\"hooks\": [{\"type\": \"http\", \"url\": \"http://127.0.0.1:8891/claude/hooks/user-prompt-submit\"}]}]}}");
            string claudeJson = Path.Combine(root, ".claude.json");
            File.WriteAllText(claudeJson, "{\"numStartups\": 3, \"mcpServers\": {\"agentproxy\": {\"type\": \"http\"}, \"other\": {\"type\": \"stdio\"}}}");
            try
            {
                Equal<string>(null, new ClaudeConfigCleaner(claudeDir, claudeJson).Clean(), "no problems");
                True(!Directory.Exists(Path.Combine(claudeDir, "skills", "agentproxy")), "skill removed");
                new ClaudeConfigCleaner(otherClaude, Path.Combine(root, "absent.json")).Clean();
                True(File.Exists(Path.Combine(otherClaude, "skills", "agentproxy", "notes.md"))
                    && !File.Exists(Path.Combine(otherClaude, "skills", "agentproxy", "SKILL.md")), "foreign file kept");
                var serializer = new System.Web.Script.Serialization.JavaScriptSerializer();
                string settings = serializer.Serialize(serializer.DeserializeObject(File.ReadAllText(Path.Combine(claudeDir, "settings.json"))));
                Equal("{\"model\":\"opus\",\"hooks\":{\"SessionStart\":[{\"hooks\":[{\"type\":\"command\",\"command\":\"mine.py\"}]}]}}", settings, "settings");
                string json = serializer.Serialize(serializer.DeserializeObject(File.ReadAllText(claudeJson)));
                Equal("{\"numStartups\":3,\"mcpServers\":{\"other\":{\"type\":\"stdio\"}}}", json, "claude.json");
            }
            finally
            {
                Directory.Delete(root, true);
            }
        }

        private static void DashArguments()
        {
            string[] normalized = CommandLine.Normalize(new[] { "--silent", "-noautostart", "--option:claude=0", @"/dir=C:\X", @"C:\path" });
            Equal(@"/silent|/noautostart|/option:claude=0|/dir=C:\X|C:\path", string.Join("|", normalized), "normalized");
        }

        private static void SilentRejectsUnknown()
        {
            Throws<ArgumentException>(() => SilentSetup.Parse(new[] { "/silent", "/fast" }, Options(), "C:\\T", true), "unknown flag");
            Throws<ArgumentException>(() => SilentSetup.Parse(new[] { "/option:nope=1" }, Options(), "C:\\T", true), "unknown option");
            Throws<ArgumentException>(() => SilentSetup.Parse(new[] { "/option:claude=yes" }, Options(), "C:\\T", true), "bad value");
        }

        private static void ResetSetupLog()
        {
            SetStaticField(typeof(SetupLog), "started", false);
            foreach (string path in new[] { SetupLog.FilePath, SetupLog.PreviousFilePath })
            {
                if (File.Exists(path)) File.Delete(path);
            }
        }

        private static string[] SetupLogLines()
        {
            return File.ReadAllLines(SetupLog.FilePath);
        }

        private static void SetupLogHeaderOncePerRun()
        {
            ResetSetupLog();
            SetupLog.Append("first");
            SetupLog.Start();
            SetupLog.Append("second");
            string[] lines = SetupLogLines();
            Equal(3, lines.Length, "lines: " + string.Join("|", lines));
            True(lines[0].Contains("  === " + AppIdentity.Name + " " + AppIdentity.Version + ", "), "header goes first even before Start: " + lines[0]);
            True(lines[1].EndsWith("  first") && lines[2].EndsWith("  second"), "lines after the header: " + string.Join("|", lines));
        }

        private static void SetupLogKeepsPreviousRuns()
        {
            ResetSetupLog();
            SetupLog.Start();
            SetupLog.Append("first run");
            SetStaticField(typeof(SetupLog), "started", false);
            SetupLog.Start();
            SetupLog.Append("second run");
            string[] lines = SetupLogLines();
            Equal(4, lines.Length, "lines: " + string.Join("|", lines));
            True(lines[1].EndsWith("  first run"), "previous run kept");
            True(lines[2].Contains("  === "), "second run starts with its header");
            True(!File.Exists(SetupLog.PreviousFilePath), "small journal not moved");
        }

        private static void SetupLogMovesLargeJournal()
        {
            ResetSetupLog();
            File.WriteAllText(SetupLog.PreviousFilePath, "older");
            string large = new string('x', 512 * 1024 + 1);
            File.WriteAllText(SetupLog.FilePath, large);
            SetupLog.Start();
            Equal((long)large.Length, new FileInfo(SetupLog.PreviousFilePath).Length, "large journal moved over the older copy");
            Equal(1, SetupLogLines().Length, "new journal starts with the header");
            ResetSetupLog();
            File.WriteAllText(SetupLog.FilePath, new string('x', 512 * 1024));
            SetupLog.Start();
            True(!File.Exists(SetupLog.PreviousFilePath), "journal of exactly 512 KB stays");
        }

        private static void SetupLogLineWithoutHeader()
        {
            ResetSetupLog();
            string large = new string('x', 512 * 1024 + 1);
            File.WriteAllText(SetupLog.FilePath, large + Environment.NewLine);
            SetupLog.AppendWithoutHeader("another setup");
            True(!File.Exists(SetupLog.PreviousFilePath), "running journal is not moved aside");
            string[] lines = SetupLogLines();
            Equal(2, lines.Length, "lines: " + lines.Length);
            True(lines[1].EndsWith("  another setup") && !lines[1].Contains("==="), "one line without a header: " + lines[1]);
        }

        private static bool IsVerifiedCopy(string path, string sha256)
        {
            return (bool)CallStatic(typeof(UpdateChecker), "IsVerifiedCopy", path, new UpdateRelease("0.2", "u", 3, sha256));
        }

        private static void DownloadedCopyReuse()
        {
            string path = SandboxFile("AgentProxySetup.exe");
            const string abcHash = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
            File.WriteAllText(path, "abc");
            try
            {
                Equal(true, IsVerifiedCopy(path, abcHash), "same sha256 is reused");
                Equal(false, IsVerifiedCopy(path, new string('0', 64)), "other sha256 is downloaded again");
                Equal(false, IsVerifiedCopy(path, null), "release without sha256 is downloaded again");
                using (new FileStream(path, FileMode.Open, FileAccess.ReadWrite, FileShare.None))
                {
                    Equal(false, IsVerifiedCopy(path, abcHash), "locked file is downloaded again");
                }
                File.Delete(path);
                Equal(false, IsVerifiedCopy(path, abcHash), "no file");
            }
            finally
            {
                if (File.Exists(path)) File.Delete(path);
            }
        }

        private static void RejectedLockedDownloadKeepsReason()
        {
            string path = SandboxFile("AgentProxySetup.exe.part");
            File.WriteAllText(path, "abc");
            try
            {
                const string abcHash = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
                using (new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read))
                {
                    string sizeReason = null;
                    try
                    {
                        UpdateChecker.Verify(path, new UpdateRelease("0.2", "u", 4, abcHash));
                    }
                    catch (IOException error)
                    {
                        sizeReason = error.Message;
                    }
                    Equal("файл скачался не полностью", sizeReason, "size mismatch reason");
                    string hashReason = null;
                    try
                    {
                        UpdateChecker.Verify(path, new UpdateRelease("0.2", "u", 3, new string('0', 64)));
                    }
                    catch (IOException error)
                    {
                        hashReason = error.Message;
                    }
                    True(hashReason != null && hashReason.StartsWith("контрольная сумма"), "hash mismatch reason: " + hashReason);
                }
                True(File.Exists(path), "held file is left in place");
            }
            finally
            {
                if (File.Exists(path)) File.Delete(path);
            }
        }

        private static void PartialDownloadRemovedQuietly()
        {
            string path = SandboxFile("AgentProxySetup.exe.part");
            File.WriteAllText(path, "abc");
            CallStatic(typeof(UpdateChecker), "DeleteQuietly", path);
            True(!File.Exists(path), "partial file removed");
            CallStatic(typeof(UpdateChecker), "DeleteQuietly", path);
            File.WriteAllText(path, "abc");
            using (new FileStream(path, FileMode.Open, FileAccess.ReadWrite, FileShare.None))
            {
                CallStatic(typeof(UpdateChecker), "DeleteQuietly", path);
            }
            True(File.Exists(path), "locked partial file is left without an error");
            File.Delete(path);
        }

        private static void FailedDownloadLeavesNoPartial()
        {
            int port = FreePort();
            var listener = new System.Net.HttpListener();
            listener.Prefixes.Add("http://127.0.0.1:" + port + "/");
            listener.Start();
            string versionText = "0.0." + new Random().Next(100000, 999999);
            string target = UpdateChecker.InstallerPath((string)CallStatic(typeof(UpdateChecker), "DownloadsDirectory"), versionText);
            string folder = Path.GetDirectoryName(target);
            try
            {
                listener.BeginGetContext(result =>
                {
                    System.Net.HttpListenerContext context = listener.EndGetContext(result);
                    byte[] body = new byte[] { 97, 98, 99 };
                    context.Response.ContentLength64 = body.Length;
                    context.Response.OutputStream.Write(body, 0, body.Length);
                    context.Response.Close();
                }, null);
                Directory.CreateDirectory(folder);
                File.WriteAllText(target, "old");
                var release = new UpdateRelease(versionText, "http://127.0.0.1:" + port + "/AgentProxySetup.exe", 3, null);
                using (new FileStream(target, FileMode.Open, FileAccess.ReadWrite, FileShare.None))
                {
                    bool reused;
                    Throws<IOException>(() => UpdateChecker.Download(release, out reused), "locked target fails the download");
                }
                True(!File.Exists(target + ".part"), "partial file removed after the failure");
            }
            finally
            {
                listener.Stop();
                if (Directory.Exists(folder)) Directory.Delete(folder, true);
            }
        }

        private static string SandboxFile(string name)
        {
            return Path.Combine(Sandbox, name);
        }

        private static object StaticField(Type type, string name)
        {
            return type.GetField(name, BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public).GetValue(null);
        }

        private static void SetStaticField(Type type, string name, object value)
        {
            type.GetField(name, BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public).SetValue(null, value);
        }

        private static object CallStatic(Type type, string name, params object[] arguments)
        {
            try
            {
                return type.GetMethod(name, BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public).Invoke(null, arguments);
            }
            catch (TargetInvocationException error)
            {
                throw error.InnerException;
            }
        }

        private static string Today()
        {
            return DateTime.Now.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
        }

        private static string DaysAgo(int days)
        {
            return DateTime.Today.AddDays(-days).ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
        }

        private static Dictionary<string, UsageDay> UsageDays()
        {
            return (Dictionary<string, UsageDay>)StaticField(typeof(Usage), "Days");
        }

        private static void ResetUsage()
        {
            CallStatic(typeof(Usage), "Forget");
            ((Dictionary<string, string>)StaticField(typeof(Usage), "State")).Clear();
            SetStaticField(typeof(Usage), "installId", null);
            SetStaticField(typeof(Usage), "lastReadFailure", null);
            SetStaticField(typeof(Usage), "lastOutcome", null);
            foreach (string name in new[] { "usage-days.txt", "usage-id.txt", "usage-statistics.txt" })
            {
                if (File.Exists(SandboxFile(name))) File.Delete(SandboxFile(name));
            }
        }

        private static string[] DaysLines()
        {
            return File.ReadAllLines(SandboxFile("usage-days.txt"));
        }

        private static void UsageCountersRoundTrip()
        {
            ResetUsage();
            UsageConsent.Set(true);
            Usage.Hit("menu.about");
            Usage.Add("mcp.list_flows", 3);
            Usage.Hit("menu.about");
            string[] lines = DaysLines();
            Equal(1, lines.Length, "one day");
            Equal(Today() + "\t0\tmenu.about=2,mcp.list_flows=3\t" + AppIdentity.Version, lines[0], "day line");
        }

        private static void UsagePacketShape()
        {
            ResetUsage();
            UsageConsent.Set(true);
            Usage.Hit("menu.about");
            Usage.Hit("menu.about");
            Usage.Add("mcp.list_flows", 3);
            Usage.SetState("rules", 2);
            Usage.SetState("verify_upstream", true);
            UsageDay day = UsageDays()[Today()];
            string packet = (string)CallStatic(typeof(Usage), "Packet", Today(), day);
            Dictionary<string, object> json = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(packet);
            string id = (string)json["id"];
            True(Regex.IsMatch(id, "^[0-9a-f]{32}$"), "id: " + id);
            Equal(File.ReadAllText(SandboxFile("usage-id.txt")).Trim(), id, "id saved");
            Equal(Today(), (string)json["day"], "day");
            Equal(AppIdentity.Version, (string)json["version"], "version");
            True(Regex.IsMatch((string)json["windows"], @"^\d+(\.\d+){1,3}$"), "windows: " + json["windows"]);
            True(packet.Contains("\"events\":{\"menu.about\":2,\"mcp.list_flows\":3}"), "events: " + packet);
            True(packet.Contains("\"state\":{\"rules\":\"2\",\"verify_upstream\":\"true\"}"), "state: " + packet);
            string past = (string)CallStatic(typeof(Usage), "Packet", "2000-01-01", day);
            True(past.Contains("\"state\":{}"), "past day without state: " + past);
            Usage.SetState("idle_effect", DayOfWeek.Monday);
            Usage.SetState("adapter", "Fortinet");
            var state = (Dictionary<string, string>)StaticField(typeof(Usage), "State");
            Equal("monday", state["idle_effect"], "enum lower case");
            Equal("fortinet", state["adapter"], "text lower case");
            var odd = new UsageDay { Version = "1" };
            odd.Events["q\"b\\c\nd"] = 1;
            string escaped = (string)CallStatic(typeof(Usage), "Packet", "2000-01-01", odd);
            var parsed = (Dictionary<string, object>)new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(escaped)["events"];
            True(parsed.ContainsKey("q\"b\\c\nd"), "escaped name round trip: " + escaped);
        }

        private static void UsageWithoutConsent()
        {
            ResetUsage();
            Equal(false, UsageConsent.IsGiven, "no file, no consent");
            Equal(true, UsageConsent.InstallerDefault, "installer suggests on");
            Usage.Hit("menu.about");
            True(!File.Exists(SandboxFile("usage-days.txt")), "nothing counted without consent");
            UsageConsent.Set(true);
            Usage.Hit("menu.about");
            True(File.Exists(SandboxFile("usage-days.txt")), "counted with consent");
            UsageConsent.Set(false);
            Equal("off", File.ReadAllText(SandboxFile("usage-statistics.txt")), "refusal saved");
            True(!File.Exists(SandboxFile("usage-days.txt")), "counters removed on refusal");
            Equal(false, UsageConsent.InstallerDefault, "installer keeps refusal");
            Usage.Hit("menu.about");
            True(!File.Exists(SandboxFile("usage-days.txt")), "nothing counted after refusal");
            Equal(0, UsageDays().Count, "days forgotten");
        }

        private static void UsageConsentFile()
        {
            ResetUsage();
            File.WriteAllText(SandboxFile("usage-statistics.txt"), "on\r\n");
            Equal(true, UsageConsent.IsGiven, "on with line break");
            using (new FileStream(SandboxFile("usage-statistics.txt"), FileMode.Open, FileAccess.ReadWrite, FileShare.None))
            {
                Equal(false, UsageConsent.IsGiven, "unreadable file is no consent");
                Equal(false, UsageConsent.InstallerDefault, "unreadable file is not offered as on");
            }
            File.WriteAllText(SandboxFile("usage-statistics.txt"), "yes");
            Equal(false, UsageConsent.IsGiven, "unknown value is no consent");
            Equal(false, UsageConsent.InstallerDefault, "unknown value is not offered as on");
        }

        private static void UsageMergeAfterFailedRead()
        {
            ResetUsage();
            UsageConsent.Set(true);
            string stored = Today() + "\t1\tmenu.about=5\t0.10";
            File.WriteAllLines(SandboxFile("usage-days.txt"), new[] { stored });
            using (new FileStream(SandboxFile("usage-days.txt"), FileMode.Open, FileAccess.ReadWrite, FileShare.None))
            {
                Usage.Hit("menu.exit");
                Usage.Hit("menu.exit");
            }
            Equal(stored, string.Join("|", DaysLines()), "file untouched while unreadable");
            True(File.ReadAllText(AppLog.FilePath).Contains("usage statistics: counters not read"), "failure logged");
            Usage.Hit("menu.exit");
            Equal(Today() + "\t0\tmenu.about=5,menu.exit=3\t" + AppIdentity.Version, string.Join("|", DaysLines()), "merged");
        }

        private static void UsageRetention()
        {
            ResetUsage();
            UsageConsent.Set(true);
            File.WriteAllLines(SandboxFile("usage-days.txt"), new[]
            {
                DaysAgo(10) + "\t0\tmenu.about=1\t0.10",
                DaysAgo(6) + "\t1\tmenu.about=5,bad,x=-1\t0.10",
                "garbage line"
            });
            Usage.Hit("menu.about");
            string[] lines = DaysLines();
            Equal(2, lines.Length, "days kept: " + string.Join("|", lines));
            Equal(DaysAgo(6) + "\t1\tmenu.about=5\t0.10", lines[0], "six days ago kept as sent, broken items dropped");
            Equal(Today() + "\t0\tmenu.about=1\t" + AppIdentity.Version, lines[1], "today");
        }

        private static void UsageSentRevision()
        {
            foreach (int status in new[] { 200, 400, 413 }) True(Usage.IsFinalAnswer(status), "final " + status);
            foreach (int status in new[] { 429, 503, 500 }) True(!Usage.IsFinalAnswer(status), "retry " + status);
            ResetUsage();
            UsageConsent.Set(true);
            Usage.Hit("menu.about");
            CallStatic(typeof(Usage), "Packet", Today(), UsageDays()[Today()]);
            int packed = UsageDays()[Today()].Revision;
            Usage.Hit("menu.about");
            Usage.MarkSent(Today(), packed);
            Equal(false, UsageDays()[Today()].Sent, "changed after packet is not sent");
            True(DaysLines()[0].Contains("\t0\t"), "file not marked");
            Usage.MarkSent(Today(), UsageDays()[Today()].Revision);
            Equal(true, UsageDays()[Today()].Sent, "current revision sent");
            True(DaysLines()[0].Contains("\t1\t"), "file marked");
            Usage.Hit("menu.about");
            Equal(false, UsageDays()[Today()].Sent, "new event unmarks");
        }

        private static void UsageSetConsentRefusal()
        {
            ResetUsage();
            UsageConsent.Set(true);
            Usage.Hit("menu.about");
            Usage.SetConsent(false);
            Equal(0, UsageDays().Count, "days forgotten at once");
            Equal(false, (bool)StaticField(typeof(Usage), "loaded"), "counters to be read again");
            True(!File.Exists(SandboxFile("usage-days.txt")), "counters removed");
            Equal("off", File.ReadAllText(SandboxFile("usage-statistics.txt")), "refusal saved");
            ResetUsage();
            UsageConsent.Set(true);
            Usage.Hit("menu.about");
            File.SetAttributes(SandboxFile("usage-days.txt"), FileAttributes.ReadOnly);
            try
            {
                Throws<UnauthorizedAccessException>(() => Usage.SetConsent(false), "counters not removed");
                Equal(0, UsageDays().Count, "days forgotten even when the counters stay on disk");
                Equal(false, UsageConsent.IsGiven, "refusal saved before the failure");
            }
            finally
            {
                File.SetAttributes(SandboxFile("usage-days.txt"), FileAttributes.Normal);
            }
        }

        private static void UsageSaveAfterRefusal()
        {
            ResetUsage();
            UsageConsent.Set(true);
            Usage.Hit("menu.about");
            int revision = UsageDays()[Today()].Revision;
            File.WriteAllText(SandboxFile("usage-statistics.txt"), "off");
            File.Delete(SandboxFile("usage-days.txt"));
            CallStatic(typeof(Usage), "Save");
            Usage.MarkSent(Today(), revision);
            True(!File.Exists(SandboxFile("usage-days.txt")), "nothing written back after refusal");
        }

        private static void UsageConsentReenabled()
        {
            ResetUsage();
            Usage.SetConsent(true);
            Usage.Hit("menu.about");
            Usage.Hit("menu.about");
            Usage.SetConsent(false);
            Usage.SetConsent(true);
            Usage.Hit("menu.exit");
            Equal(Today() + "\t0\tmenu.exit=1\t" + AppIdentity.Version, string.Join("|", DaysLines()), "old counters gone");
        }

        private static void UsageStateUnmarksToday()
        {
            ResetUsage();
            UsageConsent.Set(true);
            Usage.Hit("menu.about");
            Usage.MarkSent(Today(), UsageDays()[Today()].Revision);
            int revision = UsageDays()[Today()].Revision;
            Usage.SetState("rules", 2);
            Equal(false, UsageDays()[Today()].Sent, "state change unmarks");
            True(UsageDays()[Today()].Revision > revision, "revision grows");
            Usage.MarkSent(Today(), UsageDays()[Today()].Revision);
            Usage.SetState("rules", 2);
            Equal(true, UsageDays()[Today()].Sent, "same state keeps sent");
            ResetUsage();
            UsageConsent.Set(true);
            Usage.SetState("rules", 3);
            Equal(0, UsageDays().Count, "state alone creates no day");
        }

        private static void UsageSendWithoutConsent()
        {
            ResetUsage();
            UsageDays()[Today()] = new UsageDay { Version = AppIdentity.Version };
            List<string> bodies = ServeUsage(new[] { 200 }, null, () => CallStatic(typeof(Usage), "SendPending"));
            Equal(0, bodies.Count, "nothing posted");
            Equal(0, UsageDays().Count, "days forgotten");
            True(!File.Exists(SandboxFile("usage-days.txt")), "no counters file");
            True(!File.Exists(SandboxFile("usage-id.txt")), "no install id");
        }

        private static void UsageSendMarksAnsweredDays()
        {
            ResetUsage();
            UsageConsent.Set(true);
            File.WriteAllLines(SandboxFile("usage-days.txt"), new[] { DaysAgo(1) + "\t0\tmenu.about=2\t0.10", DaysAgo(2) + "\t1\tmenu.about=1\t0.10" });
            Usage.Hit("menu.exit");
            Usage.SetState("rules", 2);
            List<string> bodies = ServeUsage(new[] { 200 }, null, () => CallStatic(typeof(Usage), "SendPending"));
            Equal(2, bodies.Count, "unsent days posted: " + string.Join(" | ", bodies.ToArray()));
            True(bodies[0].Contains("\"day\":\"" + DaysAgo(1) + "\"") && bodies[0].Contains("\"state\":{}"), "past day without state: " + bodies[0]);
            True(bodies[1].Contains("\"day\":\"" + Today() + "\"") && bodies[1].Contains("\"rules\":\"2\""), "today with state: " + bodies[1]);
            foreach (string line in DaysLines()) True(line.Contains("\t1\t"), "marked: " + line);
            ResetUsage();
            UsageConsent.Set(true);
            Usage.Hit("menu.exit");
            bodies = ServeUsage(new[] { 503 }, null, () => CallStatic(typeof(Usage), "SendPending"));
            Equal(1, bodies.Count, "posted once");
            True(DaysLines()[0].Contains("\t0\t"), "retry answer leaves the day unsent");
        }

        private static void UsageRefusalDuringSend()
        {
            ResetUsage();
            UsageConsent.Set(true);
            File.WriteAllLines(SandboxFile("usage-days.txt"), new[] { DaysAgo(1) + "\t0\tmenu.about=2\t0.10" });
            Usage.Hit("menu.exit");
            List<string> bodies = ServeUsage(new[] { 200 }, index => Usage.SetConsent(false), () => CallStatic(typeof(Usage), "SendPending"));
            Equal(1, bodies.Count, "second day not posted after refusal");
            True(!File.Exists(SandboxFile("usage-days.txt")), "no counters written back");
            ResetUsage();
            UsageConsent.Set(true);
            File.WriteAllLines(SandboxFile("usage-days.txt"), new[] { DaysAgo(1) + "\t0\tmenu.about=2\t0.10" });
            Usage.Hit("menu.exit");
            bodies = ServeUsage(new[] { 200 }, index =>
            {
                Usage.SetConsent(false);
                Usage.SetConsent(true);
                Usage.Hit("menu.about");
            }, () => CallStatic(typeof(Usage), "SendPending"));
            Equal(1, bodies.Count, "packets of forgotten counters not posted after re-enabling");
            Equal(Today() + "\t0\tmenu.about=1\t" + AppIdentity.Version, string.Join("|", DaysLines()), "new counters not marked by the old send");
            ResetUsage();
            UsageConsent.Set(true);
            Usage.Hit("menu.exit");
            bodies = ServeUsage(new[] { 200 }, index =>
            {
                Usage.SetConsent(false);
                Usage.SetConsent(true);
                Usage.Hit("menu.about");
            }, () => CallStatic(typeof(Usage), "SendPending"));
            Equal(1, bodies.Count, "today posted once");
            Equal(Today() + "\t0\tmenu.about=1\t" + AppIdentity.Version, string.Join("|", DaysLines()), "same revision of new counters not marked by the old answer");
        }

        private static void UsageMidnight()
        {
            object clock = StaticField(typeof(Usage), "clock");
            DateTime evening = DateTime.Today.AddDays(-1).AddHours(23).AddMinutes(59);
            try
            {
                ResetUsage();
                UsageConsent.Set(true);
                SetStaticField(typeof(Usage), "clock", (Func<DateTime>)(() => evening));
                Usage.Hit("menu.about");
                Usage.SetState("rules", 2);
                SetStaticField(typeof(Usage), "clock", (Func<DateTime>)(() => evening.AddMinutes(2)));
                Usage.Hit("menu.exit");
                Equal(DaysAgo(1) + "\t0\tmenu.about=1\t" + AppIdentity.Version + "|" + Today() + "\t0\tmenu.exit=1\t" + AppIdentity.Version,
                    string.Join("|", DaysLines()), "each day counted on its own");
                List<string> bodies = ServeUsage(new[] { 200 }, null, () => CallStatic(typeof(Usage), "SendPending"));
                Equal(2, bodies.Count, "both days posted");
                True(bodies[0].Contains("\"day\":\"" + DaysAgo(1) + "\"") && bodies[0].Contains("\"state\":{}"), "yesterday without state: " + bodies[0]);
                True(bodies[1].Contains("\"day\":\"" + Today() + "\"") && bodies[1].Contains("\"rules\":\"2\""), "state goes with the new day: " + bodies[1]);
                SetStaticField(typeof(Usage), "clock", (Func<DateTime>)(() => evening.AddDays(8)));
                Usage.Hit("menu.about");
                Equal(1, DaysLines().Length, "days older than a week dropped by the clock: " + string.Join("|", DaysLines()));
            }
            finally
            {
                SetStaticField(typeof(Usage), "clock", clock);
            }
        }

        private static void UsageConsentOnKeepsCounters()
        {
            ResetUsage();
            UsageConsent.Set(true);
            Usage.Hit("menu.about");
            UsageConsent.Set(true);
            Equal(Today() + "\t0\tmenu.about=1\t" + AppIdentity.Version, string.Join("|", DaysLines()), "repeated consent keeps unsent counters");
            Usage.SetConsent(true);
            Usage.Hit("menu.about");
            Equal(Today() + "\t0\tmenu.about=2\t" + AppIdentity.Version, string.Join("|", DaysLines()), "consent from settings keeps counters");
        }

        private static void UsageStaleTemporaryFile()
        {
            ResetUsage();
            UsageConsent.Set(true);
            Usage.Hit("menu.about");
            File.WriteAllText(SandboxFile("usage-days.txt.tmp"), "left by a killed process");
            Usage.Hit("menu.about");
            True(!File.Exists(SandboxFile("usage-days.txt.tmp")), "temporary file of a killed process taken by the next save");
            Equal(Today() + "\t0\tmenu.about=2\t" + AppIdentity.Version, string.Join("|", DaysLines()), "stale temporary file not read");
        }

        private static void UsageHeldFile()
        {
            ResetUsage();
            UsageConsent.Set(true);
            Usage.Hit("menu.about");
            using (new FileStream(SandboxFile("usage-days.txt"), FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
            {
                Usage.Hit("menu.about");
                Equal(Today() + "\t0\tmenu.about=1\t" + AppIdentity.Version, string.Join("|", DaysLines()), "file not replaced while it cannot be swapped");
            }
            True(File.ReadAllText(AppLog.FilePath).Contains("usage statistics: counters not saved"), "failure logged");
            Usage.Hit("menu.about");
            Equal(Today() + "\t0\tmenu.about=3\t" + AppIdentity.Version, string.Join("|", DaysLines()), "counted in memory and written on the next save");
            True(!File.Exists(SandboxFile("usage-days.txt.tmp")), "no temporary file left");
        }

        private static void UsageConsentFileOffDuringSend()
        {
            ResetUsage();
            UsageConsent.Set(true);
            File.WriteAllLines(SandboxFile("usage-days.txt"), new[] { DaysAgo(1) + "\t0\tmenu.about=2\t0.10" });
            Usage.Hit("menu.exit");
            List<string> bodies = ServeUsage(new[] { 200 }, index => File.WriteAllText(SandboxFile("usage-statistics.txt"), "off"), () => CallStatic(typeof(Usage), "SendPending"));
            Equal(1, bodies.Count, "refusal written to the file stops the rest");
        }

        private static void UsageHitDuringSend()
        {
            ResetUsage();
            UsageConsent.Set(true);
            Usage.Hit("menu.exit");
            List<string> bodies = ServeUsage(new[] { 200 }, index => Usage.Hit("menu.about"), () => CallStatic(typeof(Usage), "SendPending"));
            Equal(1, bodies.Count, "posted once");
            Equal(Today() + "\t0\tmenu.exit=1,menu.about=1\t" + AppIdentity.Version, string.Join("|", DaysLines()), "event counted during the send keeps the day unsent");
        }

        private static void SettingsManualYieldKept()
        {
            File.WriteAllText(EngineSettings.FilePath, "{\"proxy_port\": 9000, \"api_port\": 9001, \"verify_upstream\": false}");
            EngineSettings shown = EngineSettings.Load();
            File.WriteAllText(EngineSettings.FilePath, "{\"proxy_port\": 9000, \"api_port\": 9001, \"verify_upstream\": false, \"yield_to_charles\": true}");
            Equal(false, EngineSettings.Load().TakeChanges(shown, 9000, 9001, false, false), "manual yield edit kept when the window changed nothing");
            EngineSettings current = EngineSettings.Load();
            Equal(true, current.TakeChanges(shown, 9002, 9001, false, false), "proxy changed over a manual yield edit");
            Equal(true, current.YieldToCharles, "manual yield to charles kept");
            File.Delete(EngineSettings.FilePath);
        }

        private static void SettingsAlreadyInFile()
        {
            File.WriteAllText(EngineSettings.FilePath, "{\"proxy_port\": 9000, \"api_port\": 9001, \"verify_upstream\": false}");
            EngineSettings shown = EngineSettings.Load();
            File.WriteAllText(EngineSettings.FilePath, "{\"proxy_port\": 9000, \"api_port\": 9003, \"verify_upstream\": true, \"yield_to_charles\": true}");
            Equal(false, EngineSettings.Load().TakeChanges(shown, 9000, 9003, true, true), "window changes already in the file need no write");
            File.Delete(EngineSettings.FilePath);
        }

        private static void SetupConsentWriteFailure()
        {
            ResetUsage();
            string target = Path.Combine(Sandbox, "setup-target");
            Directory.CreateDirectory(target);
            string consent = SandboxFile("usage-statistics.txt");
            File.WriteAllText(consent, "on");
            File.SetAttributes(consent, FileAttributes.ReadOnly);
            try
            {
                var request = new InstallRequest { TargetDirectory = target };
                string message = null;
                try
                {
                    SetupProfile.BeforeExtract(request, (step, text) => { }, new List<string>());
                }
                catch (InvalidOperationException error)
                {
                    message = error.Message;
                }
                True(message != null && message.Contains("статистике использования") && message.Contains(AppIdentity.DataDirectory), "setup stops with the folder and reason: " + message);
                Equal("on", File.ReadAllText(consent), "consent file untouched");
            }
            finally
            {
                File.SetAttributes(consent, FileAttributes.Normal);
                Directory.Delete(target, true);
            }
        }

        private static void UsageTemporaryFile()
        {
            ResetUsage();
            UsageConsent.Set(true);
            Usage.Hit("menu.about");
            Usage.Hit("menu.about");
            True(!File.Exists(SandboxFile("usage-days.txt.tmp")), "no temporary file left");
            Equal(Today() + "\t0\tmenu.about=2\t" + AppIdentity.Version, string.Join("|", DaysLines()), "replaced in place");
            File.WriteAllText(SandboxFile("usage-days.txt.tmp"), "left by a killed process");
            UsageConsent.Set(false);
            True(!File.Exists(SandboxFile("usage-days.txt.tmp")), "refusal removes the temporary file");
        }

        private static List<string> ServeUsage(int[] statuses, Action<int> received, Action send)
        {
            var bodies = new List<string>();
            var listener = new System.Net.Sockets.TcpListener(System.Net.IPAddress.Loopback, 0);
            listener.Start();
            object endpoint = StaticField(typeof(Usage), "Endpoint");
            SetStaticField(typeof(Usage), "Endpoint", "http://127.0.0.1:" + ((System.Net.IPEndPoint)listener.LocalEndpoint).Port + "/usage");
            var server = new System.Threading.Thread(() =>
            {
                try
                {
                    for (int index = 0; ; index++)
                    {
                        using (System.Net.Sockets.TcpClient client = listener.AcceptTcpClient())
                        {
                            System.Net.Sockets.NetworkStream stream = client.GetStream();
                            string body = ReadRequestBody(stream);
                            lock (bodies) bodies.Add(body);
                            if (received != null) received(index);
                            byte[] answer = System.Text.Encoding.ASCII.GetBytes("HTTP/1.1 " + statuses[Math.Min(index, statuses.Length - 1)]
                                + " X\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                            stream.Write(answer, 0, answer.Length);
                        }
                    }
                }
                catch (System.Net.Sockets.SocketException)
                {
                }
                catch (IOException)
                {
                }
                catch (ObjectDisposedException)
                {
                }
                catch (InvalidOperationException)
                {
                }
            });
            server.IsBackground = true;
            server.Start();
            try
            {
                send();
            }
            finally
            {
                listener.Stop();
                server.Join(5000);
                SetStaticField(typeof(Usage), "Endpoint", endpoint);
            }
            lock (bodies) return new List<string>(bodies);
        }

        private static string ReadRequestBody(Stream stream)
        {
            var head = new List<byte>();
            while (head.Count < 4 || head[head.Count - 4] != 13 || head[head.Count - 3] != 10 || head[head.Count - 2] != 13 || head[head.Count - 1] != 10)
            {
                int next = stream.ReadByte();
                if (next < 0) throw new IOException("request ended early");
                head.Add((byte)next);
            }
            string headers = System.Text.Encoding.ASCII.GetString(head.ToArray());
            if (headers.IndexOf("Expect: 100-continue", StringComparison.OrdinalIgnoreCase) >= 0)
            {
                byte[] proceed = System.Text.Encoding.ASCII.GetBytes("HTTP/1.1 100 Continue\r\n\r\n");
                stream.Write(proceed, 0, proceed.Length);
            }
            Match length = Regex.Match(headers, @"Content-Length:\s*(\d+)", RegexOptions.IgnoreCase);
            var body = new byte[length.Success ? int.Parse(length.Groups[1].Value, CultureInfo.InvariantCulture) : 0];
            int read = 0;
            while (read < body.Length)
            {
                int count = stream.Read(body, read, body.Length - read);
                if (count <= 0) throw new IOException("body ended early");
                read += count;
            }
            return System.Text.Encoding.UTF8.GetString(body);
        }

        private static void UpdateCheckDue()
        {
            string stamp = SandboxFile("update-check.txt");
            if (File.Exists(stamp)) File.Delete(stamp);
            Equal(DateTime.MinValue, (DateTime)CallStatic(typeof(UpdateWatcher), "LastCheck"), "no stamp");
            DateTime now = DateTime.UtcNow;
            CallStatic(typeof(UpdateWatcher), "SaveCheck", now);
            Equal(now, (DateTime)CallStatic(typeof(UpdateWatcher), "LastCheck"), "stamp round trip");
            File.WriteAllText(stamp, "yesterday");
            Equal(DateTime.MinValue, (DateTime)CallStatic(typeof(UpdateWatcher), "LastCheck"), "garbage stamp");
            Equal(false, UpdateWatcher.IsDue(now.AddHours(-23), now), "checked 23 hours ago");
            Equal(true, UpdateWatcher.IsDue(now.AddHours(-25), now), "checked 25 hours ago");
            Equal(true, UpdateWatcher.IsDue(DateTime.MinValue, now), "never checked");
            Equal(true, UpdateWatcher.IsDue(now.AddHours(2), now), "stamp in the future");
        }

        private static void UpdateWatcherSkips()
        {
            string stamp = SandboxFile("update-check.txt");
            if (File.Exists(stamp)) File.Delete(stamp);
            AutoUpdateCheck.Set(false);
            string log = File.Exists(AppLog.FilePath) ? File.ReadAllText(AppLog.FilePath) : "";
            CallStatic(typeof(UpdateWatcher), "Check");
            True(!File.Exists(stamp), "switched off, no check");
            AutoUpdateCheck.Set(true);
            CallStatic(typeof(UpdateWatcher), "SaveCheck", DateTime.UtcNow);
            string saved = File.ReadAllText(stamp);
            CallStatic(typeof(UpdateWatcher), "Check");
            Equal(saved, File.ReadAllText(stamp), "checked recently, no check");
            Equal(log, File.Exists(AppLog.FilePath) ? File.ReadAllText(AppLog.FilePath) : "", "nothing logged");
        }

        private static void ToolCallUsageApply()
        {
            ResetUsage();
            UsageConsent.Set(true);
            new ToolCallUsage().Apply(new Dictionary<string, int> { { "list_flows", 3 } });
            True(DaysLines()[0].Contains("mcp.list_flows=3"), "counted: " + DaysLines()[0]);
            ResetUsage();
            UsageConsent.Set(false);
            new ToolCallUsage().Apply(new Dictionary<string, int> { { "list_flows", 3 } });
            True(!File.Exists(SandboxFile("usage-days.txt")), "nothing counted without consent");
        }

        private static void AutoUpdateCheckSwitch()
        {
            string flag = SandboxFile("update-check-off.txt");
            if (File.Exists(flag)) File.Delete(flag);
            Equal(true, AutoUpdateCheck.IsEnabled, "enabled by default");
            AutoUpdateCheck.Set(false);
            Equal(false, AutoUpdateCheck.IsEnabled, "disabled");
            True(File.Exists(flag), "flag file written");
            AutoUpdateCheck.Set(true);
            Equal(true, AutoUpdateCheck.IsEnabled, "enabled again");
            True(!File.Exists(flag), "flag file removed");
        }

        private static void SettingsTakeChanges()
        {
            File.WriteAllText(EngineSettings.FilePath, "{\"proxy_port\": 9000, \"api_port\": 9001, \"verify_upstream\": false}");
            EngineSettings shown = EngineSettings.Load();
            Equal(false, EngineSettings.Load().TakeChanges(shown, 9000, 9001, false, false), "same values");
            Equal(true, EngineSettings.Load().TakeChanges(shown, 9002, 9001, false, false), "proxy port changed");
            Equal(true, EngineSettings.Load().TakeChanges(shown, 9000, 9002, false, false), "api port changed");
            Equal(true, EngineSettings.Load().TakeChanges(shown, 9000, 9001, true, false), "verify changed");
            Equal(true, EngineSettings.Load().TakeChanges(shown, 9000, 9001, false, true), "yield to charles changed");
            File.WriteAllText(EngineSettings.FilePath, "{\"proxy_port\": 9000, \"api_port\": 9005, \"verify_upstream\": true, \"note\": \"manual\"}");
            Equal(false, EngineSettings.Load().TakeChanges(shown, 9000, 9001, false, false), "manual edit kept when the window changed nothing");
            EngineSettings current = EngineSettings.Load();
            Equal(true, current.TakeChanges(shown, 9002, 9001, false, false), "window change over a manual edit");
            Equal(9002, current.ProxyPort, "changed in the window");
            Equal(9005, current.ApiPort, "manual api port kept");
            Equal(true, current.VerifyUpstream, "manual verify kept");
            current.Save();
            EngineSettings saved = EngineSettings.Load();
            Equal(9002, saved.ProxyPort, "saved proxy port");
            Equal(9005, saved.ApiPort, "saved manual api port");
            True(File.ReadAllText(EngineSettings.FilePath).Contains("\"note\":\"manual\""), "manual key kept");
            File.WriteAllText(EngineSettings.FilePath, "{\"proxy_port\": 9002, \"api_port\": 9001}");
            Equal(false, EngineSettings.Load().TakeChanges(shown, 9002, 9001, false, false), "window change already in the file");
            File.WriteAllText(EngineSettings.FilePath, "{broken");
            Equal(true, EngineSettings.Load().TakeChanges(EngineSettings.Load(), EngineSettings.DefaultProxyPort, EngineSettings.DefaultApiPort, true, false), "broken file rewritten");
            File.Delete(EngineSettings.FilePath);
            Equal(false, EngineSettings.Load().TakeChanges(EngineSettings.Load(), EngineSettings.DefaultProxyPort, EngineSettings.DefaultApiPort, true, false), "no file, defaults");
            File.WriteAllText(EngineSettings.FilePath, "{\"proxy_port\": 9000, \"api_port\": 9001, \"verify_upstream\": false, \"adb_path\": \"C:\\\\adb.exe\"}");
            shown = EngineSettings.Load();
            File.WriteAllText(EngineSettings.FilePath, "{broken after the window opened");
            current = EngineSettings.LoadOver(shown);
            Equal(true, current.TakeChanges(shown, 9000, 9001, true, false), "window change over a file broken later");
            Equal(9000, current.ProxyPort, "shown proxy port kept, not the default");
            Equal(9001, current.ApiPort, "shown api port kept, not the default");
            True(current.ToJson().Contains("adb_path"), "shown keys kept");
            current.Save();
            Equal("{broken after the window opened", File.ReadAllText(EngineSettings.FilePath + ".broken"), "file broken later kept aside");
            Equal(9000, EngineSettings.Load().ProxyPort, "shown values written");
            File.Delete(EngineSettings.FilePath + ".broken");
            File.Delete(EngineSettings.FilePath);
            current = EngineSettings.LoadOver(shown);
            Equal(false, current.TakeChanges(shown, 9000, 9001, false, false), "file removed, window unchanged");
            Equal(9000, current.ProxyPort, "removed file falls back to the shown values");
            File.WriteAllText(EngineSettings.FilePath, "{broken");
            EngineSettings brokenAtOpen = EngineSettings.Load();
            Equal(true, EngineSettings.LoadOver(brokenAtOpen).TakeChanges(brokenAtOpen, EngineSettings.DefaultProxyPort, EngineSettings.DefaultApiPort, true, false), "broken at open stays rewritten");
            File.Delete(EngineSettings.FilePath);
        }

        private static void SettingsBrokenKeptOnSave()
        {
            File.WriteAllText(EngineSettings.FilePath, "{broken");
            try
            {
                EngineSettings broken = EngineSettings.Load();
                broken.ProxyPort = 9100;
                broken.Save();
                Equal("{broken", File.ReadAllText(EngineSettings.FilePath + ".broken"), "broken copy");
                EngineSettings saved = EngineSettings.Load();
                True(saved.Parsed, "new file parsed");
                Equal(9100, saved.ProxyPort, "new value");
            }
            finally
            {
                File.Delete(EngineSettings.FilePath);
                File.Delete(EngineSettings.FilePath + ".broken");
            }
        }

        private static void SilentUsageStatistics()
        {
            ResetUsage();
            List<SetupOption> options = SetupProfile.Options();
            InstallRequest plain = SilentSetup.Parse(CommandLine.Normalize(new[] { "--silent" }), options, @"C:\T", true);
            Equal(true, plain.Has(UsageConsent.OptionKey), "on by default");
            InstallRequest refused = SilentSetup.Parse(CommandLine.Normalize(new[] { "--silent", "--option:usageStatistics=0" }), options, @"C:\T", true);
            Equal(false, refused.Has(UsageConsent.OptionKey), "turned off");
            UsageConsent.Set(false);
            Equal(false, SilentSetup.Parse(CommandLine.Normalize(new[] { "--silent" }), SetupProfile.Options(), @"C:\T", true).Has(UsageConsent.OptionKey), "previous refusal kept");
            UsageConsent.Set(true);
            Equal(true, SilentSetup.Parse(CommandLine.Normalize(new[] { "--silent" }), SetupProfile.Options(), @"C:\T", true).Has(UsageConsent.OptionKey), "previous consent kept");
        }
    }
}
