using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Microsoft.Win32;

// NSIS strings have a fixed length. Keep PATH in the registry's original
// representation, including unexpanded variables and the original value kind.
static class Store
{
#if TEST
    static readonly RegistryKey Hive = Registry.CurrentUser;
    const string EnvironmentKey = @"Software\mochiOS\SDKInstallerTest\Environment";
#else
    static readonly RegistryKey Hive = Registry.LocalMachine;
    const string EnvironmentKey = @"SYSTEM\CurrentControlSet\Control\Session Manager\Environment";
#endif
    const string Receipt = ".mochi-sdk";
    static readonly StringComparer IgnoreCase = StringComparer.OrdinalIgnoreCase;

    static string CommandPath(string root, string bin)
    {
        return bin == "." ? root : Path.Combine(root, bin);
    }

    static bool Matches(string entry, string folder)
    {
        return IgnoreCase.Equals(Environment.ExpandEnvironmentVariables(entry.Trim().Trim('"')).TrimEnd('\\'), folder);
    }

    static string Inside(string folder, string relative)
    {
        string path = Path.GetFullPath(Path.Combine(folder, relative));
        if (!path.StartsWith(folder + "\\", StringComparison.OrdinalIgnoreCase))
            throw new IOException("Invalid SDK path: " + relative);
        return path;
    }

    static void Update(string root, string source, string bin, List<string> path, Stack<Action> undo,
        string backup, HashSet<string> folders)
    {
        if (Directory.Exists(root) && (File.GetAttributes(root) & FileAttributes.ReparsePoint) != 0)
            throw new IOException("Expected a local SDK directory: " + root);
        string receipt = Path.Combine(root, Receipt);
        string[] previous = File.Exists(receipt) ? File.ReadAllLines(receipt) : new string[0];
        if (previous.Length > 0 && previous[0] != "")
        {
            int index = path.FindIndex(p => Matches(p, CommandPath(root, previous[0])));
            if (index >= 0) path.RemoveAt(index);
        }

        // Move only files enumerated by the last successful install.
        foreach (string relative in previous.Skip(1).Concat(new[] { Receipt }))
        {
            string old = Inside(root, relative);
            if (!File.Exists(old)) continue;
            for (string dir = Path.GetDirectoryName(old); !IgnoreCase.Equals(dir, root); dir = Path.GetDirectoryName(dir))
                folders.Add(dir);
            folders.Add(root);
            string saved = Path.Combine(backup, Guid.NewGuid().ToString("N"));
            File.Move(old, saved);
            undo.Push(() => File.Move(saved, old));
        }
        if (source == null) return;

        string command = CommandPath(root, bin);
        var files = new List<string>();
        bool add = !path.Any(p => Matches(p, command));
        if (add) path.Add(command);
        files.Add(add ? bin : "");
        foreach (string file in Directory.GetFiles(source, "*", SearchOption.AllDirectories))
        {
            string relative = file.Substring(source.Length + 1);
            string target = Inside(root, relative);
            Directory.CreateDirectory(Path.GetDirectoryName(target));
            File.Copy(file, target, false);
            undo.Push(() => File.Delete(target));
            files.Add(relative);
        }
        undo.Push(() => File.Delete(receipt));
        File.WriteAllLines(receipt, files);
    }

    static void Apply(string root, bool remove)
    {
        string staging = AppDomain.CurrentDomain.BaseDirectory;
        string backup = Path.Combine(root, ".rollback-" + Guid.NewGuid().ToString("N"));
        var undo = new Stack<Action>();
        var folders = new HashSet<string>(IgnoreCase);
        Directory.CreateDirectory(backup);
        using (RegistryKey key = Hive.OpenSubKey(EnvironmentKey, true))
        {
            if (key == null) throw new IOException("Cannot open the environment registry key.");
            const string name = "Path";
            string raw = (string)key.GetValue(name, null, RegistryValueOptions.DoNotExpandEnvironmentNames);
            RegistryValueKind kind = raw == null ? RegistryValueKind.ExpandString : key.GetValueKind(name);
            var path = String.IsNullOrEmpty(raw) ? new List<string>() : raw.Split(';').ToList();
            try
            {
                if (remove)
                {
                    foreach (string folder in Directory.GetDirectories(root))
                    {
                        if (!File.Exists(Path.Combine(folder, Receipt))) continue;
                        Update(folder, null, null, path, undo, backup, folders);
                    }
                }
                else
                {
                    foreach (string row in File.ReadLines(Path.Combine(staging, "catalog.txt")))
                    {
                        string[] sdk = row.Split(' ');
                        string source = Path.Combine(staging, "packages", sdk[0]);
                        if (Directory.Exists(source))
                            Update(Inside(root, sdk[0]), source, sdk[1], path, undo, backup, folders);
                    }
                }
                string updated = String.Join(";", path);
                if (updated.Length >= 32767) throw new IOException("System PATH is too long.");
                if (updated != raw) key.SetValue(name, updated, kind);
            }
            catch
            {
                while (undo.Count != 0) undo.Pop()();
                Directory.Delete(backup, true);
                throw;
            }
        }
        Directory.Delete(backup, true);
        foreach (string folder in folders.OrderByDescending(d => d.Length))
        {
            if (Directory.Exists(folder) && !Directory.EnumerateFileSystemEntries(folder).Any())
                Directory.Delete(folder);
        }
    }

    public static int Main(string[] args)
    {
        try
        {
            if (args.Length != 2 || (args[0] != "install" && args[0] != "remove")) return 2;
            Apply(Path.GetFullPath(args[1]), args[0] == "remove");
            return 0;
        }
        catch (Exception error)
        {
            Console.Error.WriteLine(error.Message);
            return 1;
        }
    }
}
