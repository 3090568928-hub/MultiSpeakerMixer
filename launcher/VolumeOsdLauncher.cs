// VolumeOsdLauncher.cs - tiny windowless launcher for the MultiSpeakerMixer OSD daemon.
//
// Why: Task Scheduler / hotkey tools sometimes cannot start pythonw.exe with a working
// directory reliably; a native WinExe with no console is also friendlier to AV heuristics
// than a script host. Build it yourself (no binaries are shipped in this repo):
//
//   %WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /optimize+ ^
//       /target:winexe /out:VolumeOsdLauncher.exe launcher\VolumeOsdLauncher.cs
//
// Place VolumeOsdLauncher.exe in the repository root (next to launch_console.py) or in
// .\launcher\ - it walks up from its own folder to find app\fluent_volume_osd.py.
// Extra command line arguments are forwarded (default: --daemon).
using System;
using System.Diagnostics;
using System.IO;
using System.Text;

internal static class VolumeOsdLauncher
{
    private static string FindRepoRoot()
    {
        string dir = AppDomain.CurrentDomain.BaseDirectory;
        for (int i = 0; i < 4 && dir != null; i++)
        {
            if (File.Exists(Path.Combine(dir, "app", "fluent_volume_osd.py")))
                return dir;
            DirectoryInfo parent = Directory.GetParent(dir.TrimEnd(Path.DirectorySeparatorChar));
            dir = parent == null ? null : parent.FullName;
        }
        return null;
    }

    private static string FindPythonw()
    {
        string path = Environment.GetEnvironmentVariable("PATH") ?? string.Empty;
        foreach (string part in path.Split(Path.PathSeparator))
        {
            try
            {
                string candidate = Path.Combine(part.Trim().Trim('"'), "pythonw.exe");
                if (File.Exists(candidate) && candidate.IndexOf("WindowsApps", StringComparison.OrdinalIgnoreCase) < 0)
                    return candidate;
            }
            catch (ArgumentException) { }
        }
        string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        string programs = Path.Combine(local, "Programs", "Python");
        if (Directory.Exists(programs))
        {
            string[] dirs = Directory.GetDirectories(programs, "Python3*");
            Array.Sort(dirs);
            Array.Reverse(dirs);
            foreach (string d in dirs)
            {
                string candidate = Path.Combine(d, "pythonw.exe");
                if (File.Exists(candidate)) return candidate;
            }
        }
        return null;
    }

    private static string Quote(string arg)
    {
        return "\"" + arg.Replace("\"", "\\\"") + "\"";
    }

    private static int Main(string[] args)
    {
        string root = FindRepoRoot();
        string pyw = FindPythonw();
        if (root == null || pyw == null) return 2;

        var sb = new StringBuilder("-m app.fluent_volume_osd");
        if (args.Length == 0) sb.Append(" --daemon");
        foreach (string a in args) sb.Append(' ').Append(Quote(a));

        var psi = new ProcessStartInfo
        {
            FileName = pyw,
            Arguments = sb.ToString(),
            UseShellExecute = false,
            CreateNoWindow = true,
            WindowStyle = ProcessWindowStyle.Hidden,
            WorkingDirectory = root,
        };
        using (Process p = Process.Start(psi))
        {
            if (p == null) return 1;
            p.WaitForExit();
            return p.ExitCode;
        }
    }
}
