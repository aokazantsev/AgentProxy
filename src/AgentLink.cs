using System;
using System.Collections.Generic;
using System.Threading;

namespace AgentProxy
{
    internal sealed class AgentLink
    {
        private readonly string installDirectory;
        private readonly string command;
        private readonly string[] parts;
        private readonly SynchronizationContext ui;
        private bool busy;
        private string pending;

        public bool? Installed { get; private set; }
        public bool Complete { get; private set; }
        public bool Present { get; private set; }
        public string LastProblem { get; private set; }

        public event EventHandler Changed;

        public AgentLink(string installDirectory, string command, params string[] parts)
        {
            this.installDirectory = installDirectory;
            this.command = command;
            this.parts = parts;
            Present = true;
            ui = SynchronizationContext.Current;
        }

        public bool IsBusy
        {
            get { return busy; }
        }

        public void Refresh()
        {
            Run(command + " refresh");
        }

        public void Install()
        {
            Run(command + " install");
        }

        public void Uninstall()
        {
            Run(command + " uninstall");
        }

        private void Run(string arguments)
        {
            if (busy)
            {
                pending = arguments;
                return;
            }
            busy = true;
            Notify();
            ThreadPool.QueueUserWorkItem(state =>
            {
                EngineCliResult result = EngineCli.Run(installDirectory, arguments);
                AppLog.Append("agentproxy " + arguments + ": " + result.Describe());
                EngineCliResult status = EngineCli.Run(installDirectory, command + " status");
                ui.Post(ignored => Apply(result, status), null);
            });
        }

        private void Apply(EngineCliResult action, EngineCliResult status)
        {
            busy = false;
            LastProblem = action.Succeeded ? null : ProblemText(action);
            Dictionary<string, object> data = status.Succeeded ? status.Json() : null;
            if (data != null)
            {
                Installed = Flag(data, "installed");
                bool complete = true;
                foreach (string part in parts) complete = complete && Flag(data, part);
                Complete = complete;
                object present;
                Present = !data.TryGetValue("present", out present) || !(present is bool) || (bool)present;
            }
            Notify();
            if (pending == null) return;
            string next = pending;
            pending = null;
            Run(next);
        }

        private static string ProblemText(EngineCliResult action)
        {
            Dictionary<string, object> data = action.Json();
            object error;
            if (data != null && data.TryGetValue("error", out error) && error is string) return (string)error;
            return action.Describe();
        }

        private static bool Flag(Dictionary<string, object> data, string key)
        {
            object value;
            return data.TryGetValue(key, out value) && value is bool && (bool)value;
        }

        private void Notify()
        {
            EventHandler handler = Changed;
            if (handler != null) handler(this, EventArgs.Empty);
        }
    }
}
