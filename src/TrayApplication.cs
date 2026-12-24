using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Windows.Forms;

namespace AgentProxy
{
    internal sealed class TrayApplication : ApplicationContext
    {
        private const int TooltipLimit = 63;
        private const int ProblemTextLimit = 90;
        private const int BalloonMs = 5000;
        private const string ClaudeName = "Claude Code";
        private const string DshName = "DeepSeek Harness";
        private const string OpencodeName = "OpenCode";

        private static readonly string StatisticsNoticePath = Path.Combine(AppIdentity.DataDirectory, "usage-notice.txt");
        private readonly string installDirectory = Application.StartupPath;
        private readonly NotifyIcon tray = new NotifyIcon();
        private readonly ContextMenuStrip menu = new ContextMenuStrip();
        private readonly ToolStripMenuItem stateItem = new ToolStripMenuItem { Enabled = false };
        private readonly ToolStripMenuItem claudeStateItem = new ToolStripMenuItem { Enabled = false };
        private readonly ToolStripMenuItem dshStateItem = new ToolStripMenuItem { Enabled = false };
        private readonly ToolStripMenuItem opencodeStateItem = new ToolStripMenuItem { Enabled = false };
        private readonly ToolStripMenuItem monitorItem = new ToolStripMenuItem("Открыть монитор");
        private readonly ToolStripMenuItem claudeItem = new ToolStripMenuItem();
        private readonly ToolStripMenuItem dshItem = new ToolStripMenuItem();
        private readonly ToolStripMenuItem opencodeItem = new ToolStripMenuItem();
        private readonly ToolStripMenuItem firewallItem = new ToolStripMenuItem("Разрешить Wi-Fi в брандмауэре…");
        private readonly ToolStripMenuItem restartItem = new ToolStripMenuItem("Перезапустить движок");
        private readonly ToolStripMenuItem autostartItem = new ToolStripMenuItem("Запускать при входе в Windows");
        private readonly EngineSupervisor engine;
        private readonly AgentLink claude;
        private readonly AgentLink dsh;
        private readonly AgentLink opencode;
        private readonly SynchronizationContext ui;
        private EngineState notifiedState = EngineState.Starting;
        private EngineState charlesState = EngineState.Starting;
        private Action balloonClick;
        private bool statisticsNoticePending;
        private bool dshShown;
        private bool opencodeShown;
        private bool firewallBusy;

        public TrayApplication()
        {
            AppLog.Append("=== " + AppIdentity.Name + " " + AppIdentity.Version + " start: user " + Environment.UserName
                + ", " + Environment.OSVersion.VersionString + ", .NET " + Environment.Version
                + ", install " + installDirectory + ", data " + UserDataPaths.Directory
                + ", autostart " + Autostart.IsEnabled() + ", crash reports " + CrashReportConsent.IsGiven
                + ", usage statistics " + UsageConsent.IsGiven + ", auto update " + AutoUpdateCheck.IsEnabled);
            ui = SynchronizationContext.Current ?? new WindowsFormsSynchronizationContext();
            engine = new EngineSupervisor(installDirectory);
            claude = new AgentLink(installDirectory, "claude", "mcp", "skill", "hooks");
            dsh = new AgentLink(installDirectory, "dsh", "mcp", "skill");
            opencode = new AgentLink(installDirectory, "opencode", "mcp", "skill");
            BuildMenu();
            tray.ContextMenuStrip = menu;
            tray.DoubleClick += (sender, e) =>
            {
                Usage.Hit("tray.double_click");
                OpenFromIcon();
            };
            tray.BalloonTipClicked += OnBalloonClicked;
            tray.Visible = true;
            engine.Changed += (sender, e) => UpdateView();
            claude.Changed += (sender, e) => UpdateView();
            dsh.Changed += (sender, e) => UpdateView();
            opencode.Changed += (sender, e) => UpdateView();
            UpdateView();
            statisticsNoticePending = UsageConsent.IsGiven && !File.Exists(StatisticsNoticePath);
            engine.Start();
            claude.Refresh();
            dsh.Refresh();
            opencode.Refresh();
            UpdateUsageState();
            Usage.Start();
            UpdateWatcher.Start(version => ui.Post(state => ShowUpdateBalloon(version), null));
        }

        private void BuildMenu()
        {
            monitorItem.Click += (sender, e) =>
            {
                Usage.Hit("menu.monitor");
                OpenMonitor();
            };
            claudeItem.Click += (sender, e) => ToggleClaude();
            dshItem.Click += (sender, e) => ToggleDsh();
            opencodeItem.Click += (sender, e) => ToggleOpencode();
            firewallItem.Click += (sender, e) => AllowWifi();
            restartItem.Click += (sender, e) =>
            {
                Usage.Hit("menu.engine_restart");
                charlesState = EngineState.Starting;
                engine.Restart();
            };
            autostartItem.Click += (sender, e) => ToggleAutostart();
            menu.Items.Add(stateItem);
            menu.Items.Add(claudeStateItem);
            menu.Items.Add(dshStateItem);
            menu.Items.Add(opencodeStateItem);
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add(monitorItem);
            menu.Items.Add(claudeItem);
            menu.Items.Add(dshItem);
            menu.Items.Add(opencodeItem);
            menu.Items.Add(firewallItem);
            menu.Items.Add(restartItem);
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add(new ToolStripMenuItem("Настройки…", null, (sender, e) =>
            {
                Usage.Hit("menu.settings");
                OpenSettings();
            }));
            menu.Items.Add(new ToolStripMenuItem("Журнал", null, (sender, e) =>
            {
                Usage.Hit("menu.journal");
                JournalForm.ShowSingle();
            }));
            menu.Items.Add(new ToolStripMenuItem("Проверить обновление…", null, (sender, e) =>
            {
                Usage.Hit("menu.update_check");
                UpdateForm.ShowSingle();
            }));
            menu.Items.Add(autostartItem);
            menu.Items.Add(new ToolStripMenuItem("О приложении…", null, (sender, e) =>
            {
                Usage.Hit("menu.about");
                AboutForm.ShowSingle();
            }));
            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add(new ToolStripMenuItem("Выход", null, (sender, e) =>
            {
                Usage.Hit("menu.exit");
                Quit();
            }));
            menu.Opening += (sender, e) =>
            {
                autostartItem.Checked = Autostart.IsEnabled();
                if (!dshShown &&!dsh.IsBusy && Directory.Exists(DshHome())) dsh.Refresh();
                if (!opencodeShown && !opencode.IsBusy && Directory.Exists(OpencodeConfigDir())) opencode.Refresh();
            };
        }

        private static string DshHome()
        {
            string configured = Environment.GetEnvironmentVariable("DSH_HOME");
            if (!string.IsNullOrEmpty(configured)) return configured;
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".dsh");
        }

        private static string OpencodeConfigDir()
        {
            string configured = Environment.GetEnvironmentVariable("OPENCODE_CONFIG_DIR");
            if (!string.IsNullOrEmpty(configured)) return configured;
            string xdg = Environment.GetEnvironmentVariable("XDG_CONFIG_HOME");
            if (!string.IsNullOrEmpty(xdg))
            {
                try
                {
                    return Path.Combine(xdg, "opencode");
                }
                catch (ArgumentException)
                {
                    return null;
                }
            }
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".config", "opencode");
        }

        private void UpdateView()
        {
            EngineState state = engine.State;
            EngineSettings settings = engine.Settings ?? EngineSettings.Load();
            string line = StateText(state, settings);
            stateItem.Text = AppIdentity.Name + " " + AppIdentity.Version + " — " + line;
            claudeStateItem.Text = LinkText(claude, ClaudeName);
            claudeItem.Text = LinkActionText(claude, ClaudeName);
            claudeItem.Enabled = !claude.IsBusy;
            dshShown = dsh.Installed == true || (dsh.Installed == false && dsh.Present) || dsh.LastProblem != null;
            dshStateItem.Visible = dshShown;
            dshItem.Visible = dshShown;
            dshStateItem.Text = LinkText(dsh, DshName);
            dshItem.Text = LinkActionText(dsh, DshName);
            dshItem.Enabled = !dsh.IsBusy;
            opencodeShown = opencode.Installed == true || (opencode.Installed == false && opencode.Present) || opencode.LastProblem != null;
            opencodeStateItem.Visible = opencodeShown;
            opencodeItem.Visible = opencodeShown;
            opencodeStateItem.Text = LinkText(opencode, OpencodeName);
            opencodeItem.Text = LinkActionText(opencode, OpencodeName);
            opencodeItem.Enabled = !opencode.IsBusy;
            monitorItem.Enabled = state == EngineState.Running || state == EngineState.ProxyNotListening
                || state == EngineState.PausedForCharles;
            firewallItem.Visible = engine.LastStatus != null && engine.LastStatus.WifiNeedsPermission;
            firewallItem.Enabled = !firewallBusy;
            tray.Icon = TrayIcons.For(state);
            string tooltip = AppIdentity.Name + ": " + line;
            tray.Text = tooltip.Length > TooltipLimit ? tooltip.Substring(0, TooltipLimit) : tooltip;
            NotifyProblem(state);
            NotifyCharles(state);
            NotifyStatistics(state);
            UpdateEngineUsageState(state, settings);
        }

        private void UpdateEngineUsageState(EngineState state, EngineSettings settings)
        {
            Usage.SetState("engine_running", state == EngineState.Running);
            Usage.SetState("verify_upstream", settings.VerifyUpstream);
            Usage.SetState("yield_to_charles", settings.YieldToCharles);
            if (claude.Installed != null) Usage.SetState("claude_code", claude.Installed == true && claude.Complete);
            if (dsh.Installed != null) Usage.SetState("deepseek_harness", dsh.Installed == true && dsh.Complete);
            if (opencode.Installed != null) Usage.SetState("opencode", opencode.Installed == true && opencode.Complete);
            EngineStatus status = engine.LastStatus;
            if (status == null) return;
            Usage.SetState("rules", status.Rules);
            Usage.SetState("rules_enabled", status.RulesEnabled);
        }

        private void UpdateUsageState()
        {
            Usage.SetState("autostart", Autostart.IsEnabled());
            Usage.SetState("auto_update", AutoUpdateCheck.IsEnabled);
            Usage.SetState("crash_reports", CrashReportConsent.IsGiven);
            UpdateEngineUsageState(engine.State, engine.Settings ?? EngineSettings.Load());
        }

        private void ShowBalloon(string text, ToolTipIcon icon, Action click)
        {
            balloonClick = click;
            tray.ShowBalloonTip(BalloonMs, AppIdentity.Name, text, icon);
        }

        private void ShowUpdateBalloon(string version)
        {
            ShowBalloon("Вышла версия " + version + ". Нажми, чтобы скачать и установить.", ToolTipIcon.Info, () =>
            {
                Usage.Hit("update.notify_open");
                UpdateForm.ShowSingle();
            });
        }

        private void NotifyStatistics(EngineState state)
        {
            if (!statisticsNoticePending || state == EngineState.Starting || state == EngineState.Stopped) return;
            statisticsNoticePending = false;
            if (UsageConsent.IsGiven) ShowStatisticsBalloon();
        }

        private void ShowStatisticsBalloon()
        {
            AppLog.Append("usage statistics notice shown");
            try
            {
                Directory.CreateDirectory(AppIdentity.DataDirectory);
                File.WriteAllText(StatisticsNoticePath, "shown");
            }
            catch (IOException error)
            {
                AppLog.Append("usage statistics notice mark not saved: " + error.Message);
            }
            catch (UnauthorizedAccessException error)
            {
                AppLog.Append("usage statistics notice mark not saved: " + error.Message);
            }
            ShowBalloon(AppIdentity.Name + " отправляет автору анонимную статистику: счётчики меню и инструментов MCP, без запросов, "
                + "адресов и содержимого. Состав — в README, выключить — в «Настройках».", ToolTipIcon.Info, OpenSettings);
        }

        private void OnBalloonClicked(object sender, EventArgs e)
        {
            Action click = balloonClick;
            balloonClick = null;
            if (click != null) click();
        }

        private void OpenSettings()
        {
            SettingsForm.ShowSingle(OnSettingsSaved, UpdateUsageState, () => TrayIcons.IsProblem(engine.State) || engine.State == EngineState.Stopped);
        }

        private string StateText(EngineState state, EngineSettings settings)
        {
            string detail = engine.Detail;
            if (state == EngineState.Running)
            {
                int flows = engine.LastStatus != null ? engine.LastStatus.Flows : 0;
                return "прокси 127.0.0.1:" + settings.ProxyPort + ", запросов " + flows;
            }
            if (state == EngineState.PausedForCharles) return "выключен, пока работает Charles; включится сам";
            if (state == EngineState.Starting) return "запускается…";
            if (state == EngineState.Stopped) return "остановлен";
            if (state == EngineState.PortBusy) return detail ?? "порт занят";
            if (state == EngineState.Crashed) return detail ?? "движок упал";
            return detail ?? state.ToString();
        }

        private static string LinkActionText(AgentLink link, string name)
        {
            if (link.Installed != true) return "Подключить к " + name;
            return link.Complete || !link.Present ? "Отключить от " + name : "Переподключить к " + name;
        }

        private static string LinkText(AgentLink link, string name)
        {
            if (link.IsBusy) return name + ": обновляю интеграцию…";
            if (link.LastProblem != null) return name + ": ошибка — " + Shorten(link.LastProblem, ProblemTextLimit);
            if (link.Installed == null) return name + ": проверяю…";
            if (link.Installed == false) return name + ": не подключён";
            if (!link.Present) return name + ": не найден — переустанови его или отключи";
            if (!link.Complete) return name + ": подключён не полностью — переподключи";
            return name + ": подключён";
        }

        private static string Shorten(string text, int limit)
        {
            string line = text.Replace("\r", " ").Replace("\n", " ").Trim();
            return line.Length > limit ? line.Substring(0, limit) + "…" : line;
        }

        private void NotifyProblem(EngineState state)
        {
            bool problem = TrayIcons.IsProblem(state);
            if (problem && !TrayIcons.IsProblem(notifiedState))
            {
                ShowBalloon(StateText(state, engine.Settings ?? EngineSettings.Load()) + ". Подробности — в журнале.", ToolTipIcon.Warning, null);
            }
            if (state != EngineState.Starting) notifiedState = state;
        }

        private void NotifyCharles(EngineState state)
        {
            if (state == EngineState.PausedForCharles && charlesState != EngineState.PausedForCharles)
            {
                ShowBalloon("Прокси выключен, пока работает Charles. Включится сам, когда Charles закроют.", ToolTipIcon.Info, null);
            }
            else if (state == EngineState.Running && charlesState == EngineState.PausedForCharles)
            {
                ShowBalloon("Charles закрыт — прокси снова включён.", ToolTipIcon.Info, null);
            }
            if (state != EngineState.Starting) charlesState = state;
        }

        private void OpenMonitor()
        {
            EngineSettings settings = engine.Settings ?? EngineSettings.Load();
            try
            {
                Process.Start(new ProcessStartInfo("http://127.0.0.1:" + settings.ApiPort + "/") { UseShellExecute = true });
            }
            catch (Win32Exception error)
            {
                AppLog.Append("monitor open failed: " + error.Message);
            }
        }

        private void AllowWifi()
        {
            Usage.Hit("menu.firewall_allow");
            firewallBusy = true;
            UpdateView();
            ThreadPool.QueueUserWorkItem(ignored =>
            {
                EngineCliResult result = EngineCli.Run(installDirectory, "firewall allow");
                AppLog.Append("firewall allow: " + result.Describe());
                ui.Post(state => ShowWifiAllowed(result.Succeeded), null);
            });
        }

        private void ShowWifiAllowed(bool allowed)
        {
            firewallBusy = false;
            UpdateView();
            if (allowed) ShowBalloon("Телефоны из локальной сети могут подключаться к AgentProxy по Wi-Fi.", ToolTipIcon.Info, null);
            else ShowBalloon("Правило брандмауэра не добавлено: по Wi-Fi телефон не подключится, по USB — как раньше.", ToolTipIcon.Warning, null);
        }

        private void ToggleClaude()
        {
            if (claude.Installed == true && claude.Complete)
            {
                Usage.Hit("menu.claude_disconnect");
                claude.Uninstall();
            }
            else
            {
                Usage.Hit("menu.claude_connect");
                claude.Install();
            }
        }

        private void ToggleDsh()
        {
            if (dsh.Installed == true && (dsh.Complete || !dsh.Present))
            {
                Usage.Hit("menu.dsh_disconnect");
                dsh.Uninstall();
            }
            else
            {
                Usage.Hit("menu.dsh_connect");
                dsh.Install();
            }
        }

        private void ToggleOpencode()
        {
            if (opencode.Installed == true && (opencode.Complete || !opencode.Present))
            {
                Usage.Hit("menu.opencode_disconnect");
                opencode.Uninstall();
            }
            else
            {
                Usage.Hit("menu.opencode_connect");
                opencode.Install();
            }
        }

        private void OnSettingsSaved()
        {
            charlesState = EngineState.Starting;
            engine.Restart();
            claude.Refresh();
            dsh.Refresh();
            opencode.Refresh();
        }

        private void ToggleAutostart()
        {
            bool enable = !Autostart.IsEnabled();
            Usage.Hit(enable ? "menu.autostart_on" : "menu.autostart_off");
            string problem = enable ? Autostart.Enable(Application.ExecutablePath) : Autostart.Disable();
            AppLog.Append("autostart " + (enable ? "enable" : "disable") + ": " + (problem ?? "ok"));
            Usage.SetState("autostart", Autostart.IsEnabled());
            if (problem != null) MessageBox.Show(problem, AppIdentity.Name, MessageBoxButtons.OK, MessageBoxIcon.Warning);
        }

        private void OpenFromIcon()
        {
            if (monitorItem.Enabled) OpenMonitor();
            else JournalForm.ShowSingle();
        }

        private void Quit()
        {
            AppLog.Append("exit requested");
            tray.Visible = false;
            engine.Dispose();
            ExitThread();
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                engine.Dispose();
                tray.Dispose();
                menu.Dispose();
            }
            base.Dispose(disposing);
        }
    }
}
