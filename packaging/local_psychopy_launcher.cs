using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.IO.Pipes;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;

internal static class LocalPsychoPyLauncher
{
    private static readonly string Root = Path.Combine(
        Path.GetFullPath(Path.GetTempPath()), "EVC-Local-" + Guid.NewGuid().ToString("N"));
    private const string Title = "Stroop 实验 · Local PsychoPy 轻量版";
    private const int ProbeTimeoutMs = 60000;
    private const string ProbeTimeout = "PsychoPy 环境检查超时。";

    [STAThread]
    private static int Main(string[] args)
    {
        bool reportOnly = args.Length == 1 && args[0] == "--build-info";
        bool checkOnly = args.Length > 0 && args[0] == "--check-environment";
        bool choose = args.Length == 1 && args[0] == "--choose-python";
        bool specified = args.Length == 2 && (checkOnly || args[0] == "--python");
        bool unpacked = false;
        try
        {
            if (args.Length > 0 && !choose)
                Console.SetError(new StreamWriter(Console.OpenStandardError(), new UTF8Encoding(false))
                    { AutoFlush = true });
            if (args.Length != 0 && !reportOnly && !choose && !specified &&
                !(checkOnly && args.Length == 1))
            {
                Console.Error.WriteLine("--build-info | --check-environment [python.exe] | --python python.exe | --choose-python");
                return 2;
            }

            string json;
            using (var resource = Assembly.GetExecutingAssembly().GetManifestResourceStream("LocalPsychoPyPayload"))
            using (var zip = new ZipArchive(resource, ZipArchiveMode.Read))
            {
                using (var reader = new StreamReader(zip.GetEntry("build-info.json").Open(), Encoding.UTF8))
                    json = reader.ReadToEnd();
                if (reportOnly)
                {
                    WriteOutput(json);
                    return 0;
                }
                Directory.CreateDirectory(Root);
                unpacked = true;
                zip.ExtractToDirectory(Root);
            }
            var metadata = new JavaScriptSerializer().DeserializeObject(json) as Dictionary<string, object>;
            string version = (string)metadata["psychopy_version"];
            Version parsedVersion;
            if (!Version.TryParse(version, out parsedVersion))
                throw new InvalidDataException("程序包的 PsychoPy 版本无效。");

            // Build smoke checks must not consult the real profile or installed software.
            string isolated = Environment.GetEnvironmentVariable("STROOP_LOCAL_PSYCHOPY_APPDATA_DIR");
            string local = isolated ?? Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string roaming = isolated ?? Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
            string cache = Path.Combine(local, "EVC-Lab", "stroop-efficacy-learning", "local-psychopy.txt");
            string python = null;
            string report = null;
            string hint = "需要 64 位 Python 3.11、PsychoPy " + version + "、PyQt6 和 PTB 键盘。"
                + "\n请选择可信环境中的 python.exe，或改用完整独立版（Standalone Bundle）。";
            string problem = null;
            if (!choose)
            {
                var paths = specified ? new[] { args[1] } :
                    Candidates(cache, local, roaming, version, isolated != null);
                var tried = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                var reasons = new List<string>();
                foreach (string path in paths)
                {
                    if (!tried.Add(path)) continue;
                    string failure = CheckPython(path, out report);
                    if (failure == null)
                    {
                        python = path;
                        break;
                    }
                    reasons.Add(path + "\n" + failure);
                }
                if (python == null)
                {
                    problem = reasons.Count == 0
                        ? "未找到已安装的 PsychoPy Standalone 或已初始化的 Studio 环境。"
                        : string.Join("\n\n", reasons);
                    if (checkOnly || specified)
                    {
                        Console.Error.WriteLine(problem + "\n" + hint);
                        return 1;
                    }
                }
                if (checkOnly)
                {
                    WriteOutput(report + "\n");
                    return 0;
                }
            }

            while (python == null)
            {
                if (problem != null && MessageBox.Show(
                    problem + "\n\n" + hint, Title, MessageBoxButtons.OKCancel,
                    MessageBoxIcon.Information) != DialogResult.OK)
                    return 0;
                using (var dialog = new OpenFileDialog())
                {
                    dialog.Title = "选择本机 PsychoPy 环境的 python.exe";
                    dialog.Filter = "Python 解释器 (python.exe)|python.exe";
                    dialog.CheckFileExists = true;
                    if (dialog.ShowDialog() != DialogResult.OK)
                        return 0;
                    problem = CheckPython(dialog.FileName, out report);
                    if (problem == null)
                        python = dialog.FileName;
                    else
                        problem = dialog.FileName + "\n" + problem;
                }
            }

            SaveSelection(cache, python);
            string error = RunPython(python, false, out report);
            if (error != null)
                throw new InvalidOperationException(error);
            return 0;
        }
        catch (Exception error)
        {
            if (checkOnly || reportOnly || specified)
                Console.Error.WriteLine(error.Message);
            else
                MessageBox.Show(error.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        finally
        {
            if (unpacked)
            {
                // Windows may briefly retain a terminated helper's working directory.
                for (int attempt = 0; attempt < 10; attempt++)
                {
                    try { Directory.Delete(Root, true); break; }
                    catch (DirectoryNotFoundException) { break; }
                    catch (IOException) { }
                    catch (UnauthorizedAccessException) { }
                    System.Threading.Thread.Sleep(25);
                }
            }
        }
    }

    private static void WriteOutput(string message)
    {
        byte[] bytes = Encoding.UTF8.GetBytes(message);
        using (var stdout = Console.OpenStandardOutput())
            stdout.Write(bytes, 0, bytes.Length);
    }

    private static bool LocalPath(string path)
    {
        if (string.IsNullOrEmpty(path) || path.Length < 3 || !char.IsLetter(path[0]) ||
            path[1] != ':' || (path[2] != '\\' && path[2] != '/') ||
            path.IndexOfAny(Path.GetInvalidPathChars()) != -1)
            return false;
        return new DriveInfo(path.Substring(0, 1)).DriveType == DriveType.Fixed;
    }

    private static string ReadSelection(string path)
    {
        try
        {
            if (LocalPath(path) && File.Exists(path) && new FileInfo(path).Length < 4096)
                return File.ReadAllText(path, Encoding.UTF8).Trim();
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        return null;
    }

    private static void SaveSelection(string path, string python)
    {
        // A read-only user profile should not block a verified interpreter.
        try
        {
            if (!LocalPath(path) || python == ReadSelection(path)) return;
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            string temp = path + "." + Guid.NewGuid().ToString("N");
            try
            {
                File.WriteAllText(temp, python, new UTF8Encoding(false));
                if (File.Exists(path)) File.Replace(temp, path, null);
                else File.Move(temp, path);
            }
            finally { File.Delete(temp); }
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    private static string RegisteredInstall(RegistryHive hive, RegistryView view)
    {
        // PsychoPy's NSIS installer writes UninstallDir, not an executable command.
        const string key = @"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\PsychoPy";
        try
        {
            using (var basis = RegistryKey.OpenBaseKey(hive, view))
            using (var record = basis.OpenSubKey(key))
            {
                if (record != null && (record.GetValue("Publisher") as string) == "Open Science Tools Ltd")
                    return record.GetValue("UninstallDir") as string;
            }
        }
        catch (SecurityException) { }
        catch (UnauthorizedAccessException) { }
        catch (IOException) { }
        return null;
    }

    private static IEnumerable<string> StandaloneRoots(string local, bool isolated)
    {
        if (!isolated)
        {
            foreach (var hive in new[] { RegistryHive.LocalMachine, RegistryHive.CurrentUser })
                foreach (var view in new[] { RegistryView.Registry64, RegistryView.Registry32 })
                    yield return RegisteredInstall(hive, view);
            yield return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "PsychoPy");
        }
        yield return Path.Combine(local, "Programs", "PsychoPy");
    }

    private static IEnumerable<string> Candidates(string cache, string local, string roaming,
                                                   string version, bool isolated)
    {
        string saved = ReadSelection(cache);
        if (!string.IsNullOrEmpty(saved)) yield return saved;
        foreach (string folder in StandaloneRoots(local, isolated))
        {
            if (!LocalPath(folder) || !File.Exists(Path.Combine(folder, "uninst.exe"))) continue;
            string packages = Path.Combine(folder, "Lib", "site-packages");
            if (File.Exists(Path.Combine(packages, "psychopy", "__init__.py")) &&
                File.Exists(Path.Combine(packages, "psychopy_app", "psychopyApp.py")))
                yield return Path.Combine(folder, "python.exe");
        }
        if (!LocalPath(roaming)) yield break;
        foreach (string name in new[] { version, "current" })
        {
            string folder = Path.Combine(roaming, "psychopy4", ".python", name);
            if (File.Exists(Path.Combine(folder, "pyvenv.cfg")))
                yield return Path.Combine(folder, "Scripts", "python.exe");
        }
    }

    private static string CheckPython(string python, out string report)
    {
        report = null;
        try
        {
            if (!LocalPath(python) ||
                !string.Equals(Path.GetFileName(python), "python.exe", StringComparison.OrdinalIgnoreCase) ||
                !File.Exists(python))
                return "未找到本机固定磁盘上的 python.exe，请使用完整路径。";
            return RunPython(python, true, out report);
        }
        catch (Win32Exception error) { return error.Message; }
        catch (IOException error) { return error.Message; }
        catch (UnauthorizedAccessException error) { return error.Message; }
        catch (ArgumentException error) { return error.Message; }
    }

    private static int ProbeTimeLeft(Stopwatch timer)
    {
        return (int)Math.Max(0, ProbeTimeoutMs - timer.ElapsedMilliseconds);
    }

    // A Python venv launcher can immediately spawn another interpreter. Assign
    // the process while suspended so the probe tree belongs to one private job.
    [StructLayout(LayoutKind.Sequential)]
    private struct StartupInfo
    {
        public int Size;
        public IntPtr Reserved, Desktop, Title;
        public int X, Y, Width, Height, Columns, Rows, Fill, Flags;
        public short Show, ReservedLength;
        public IntPtr ReservedData, Input, Output, Error;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct ChildInfo
    {
        public IntPtr Process, Thread;
        public int ProcessId, ThreadId;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct JobAccounting
    {
        public long UserTime, KernelTime, PeriodUserTime, PeriodKernelTime;
        public uint PageFaults, TotalProcesses, ActiveProcesses, TerminatedProcesses;
    }

    // Native JOBOBJECT_EXTENDED_LIMIT_INFORMATION for kill-on-close.
    [StructLayout(LayoutKind.Sequential)]
    private struct JobLimits
    {
        public long ProcessTime, JobTime;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSet, MaximumWorkingSet;
        public uint ProcessLimit;
        public UIntPtr Affinity;
        public uint Priority, Scheduling;
        public ulong Reads, Writes, Other, ReadBytes, WrittenBytes, OtherBytes;
        public UIntPtr ProcessMemory, JobMemory, PeakProcessMemory, PeakJobMemory;
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetInformationJobObject(SafeFileHandle job, int kind,
        ref JobLimits limits, int size);

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern SafeFileHandle CreateJobObject(IntPtr attributes, string name);

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool CreateProcess(string application, StringBuilder command,
        IntPtr processAttributes, IntPtr threadAttributes, bool inherit, int flags,
        IntPtr environment, string directory, ref StartupInfo startup, out ChildInfo child);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AssignProcessToJobObject(SafeFileHandle job, SafeFileHandle process);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern uint ResumeThread(SafeFileHandle thread);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern uint WaitForSingleObject(SafeFileHandle handle, int milliseconds);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetExitCodeProcess(SafeFileHandle process, out int code);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool TerminateProcess(SafeFileHandle process, int code);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool TerminateJobObject(SafeFileHandle job, int code);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool QueryInformationJobObject(SafeFileHandle job, int kind,
        out JobAccounting accounting, int size, IntPtr length);

    private static void FinishProbe(SafeFileHandle job, SafeFileHandle process)
    {
        // A successful probe may also leave a helper with no redirected streams.
        if (!TerminateJobObject(job, 1)) throw new Win32Exception();
        const int JobObjectBasicAccountingInformation = 1;
        var timer = Stopwatch.StartNew();
        if (WaitForSingleObject(process, 2000) != 0)
            throw new IOException("未能确认 PsychoPy 自检进程已退出。");
        JobAccounting info;
        do
        {
            if (!QueryInformationJobObject(job, JobObjectBasicAccountingInformation,
                out info, Marshal.SizeOf(typeof(JobAccounting)), IntPtr.Zero))
                throw new Win32Exception();
            if (info.ActiveProcesses == 0) return;
            System.Threading.Thread.Sleep(10);
        } while (timer.ElapsedMilliseconds < 2000);
        throw new IOException("未能确认 PsychoPy 自检进程已全部退出。");
    }

    private static Task<string> ReadTail(StreamReader reader, int limit)
    {
        // Drain the full pipe, but retain only a bounded tail of noisy library output.
        return Task.Factory.StartNew(() =>
        {
            var text = new StringBuilder();
            var block = new char[4096];
            int count;
            while ((count = reader.Read(block, 0, block.Length)) > 0)
            {
                text.Append(block, 0, count);
                if (text.Length > limit) text.Remove(0, text.Length - limit);
            }
            return text.ToString().Trim();
        }, TaskCreationOptions.LongRunning);
    }

    private static string ReadProbeReport(string path, out string report)
    {
        report = null;
        const int limit = 64 * 1024;
        const string invalid = "运行环境自检结果无效。";
        try
        {
            byte[] bytes;
            using (var reader = new BinaryReader(File.OpenRead(path)))
                bytes = reader.ReadBytes(limit + 1);
            if (bytes.Length > limit) return invalid;
            string json = new UTF8Encoding(false, true).GetString(bytes);
            var data = new JavaScriptSerializer().DeserializeObject(json) as Dictionary<string, object>;
            object executable;
            if (data == null || !data.TryGetValue("executable", out executable) ||
                string.IsNullOrWhiteSpace(executable as string)) return invalid;
            report = json.Trim();
            return null;
        }
        catch (FileNotFoundException) { return "未收到运行环境自检结果。"; }
        catch (ArgumentException) { return invalid; }
        catch (InvalidOperationException) { return invalid; }
        catch (FormatException) { return invalid; }
        catch (OverflowException) { return invalid; }
    }

    private static string RunProbe(string python, string arguments, out string report)
    {
        report = null;
        const int CreateSuspended = 0x4, CreateNoWindow = 0x08000000, UseStdHandles = 0x100;
        var timer = Stopwatch.StartNew();
        using (var job = CreateJobObject(IntPtr.Zero, null))
        using (var input = new AnonymousPipeServerStream(PipeDirection.Out, HandleInheritability.Inheritable))
        using (var output = new AnonymousPipeServerStream(PipeDirection.In, HandleInheritability.Inheritable))
        using (var error = new AnonymousPipeServerStream(PipeDirection.In, HandleInheritability.Inheritable))
        {
            if (job.IsInvalid) throw new Win32Exception();
            const int JobObjectExtendedLimitInformation = 9, KillOnJobClose = 0x2000;
            var limits = new JobLimits { LimitFlags = KillOnJobClose };
            if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation,
                ref limits, Marshal.SizeOf(typeof(JobLimits)))) throw new Win32Exception();

            var startup = new StartupInfo {
                Size = Marshal.SizeOf(typeof(StartupInfo)), Flags = UseStdHandles,
                Input = input.ClientSafePipeHandle.DangerousGetHandle(),
                Output = output.ClientSafePipeHandle.DangerousGetHandle(),
                Error = error.ClientSafePipeHandle.DangerousGetHandle()
            };
            // A failed candidate's report must never be reused by its successor.
            string reportPath = Path.Combine(Root, "probe-" + Guid.NewGuid().ToString("N") + ".json");
            var command = new StringBuilder("\"" + python + "\" " + arguments +
                " --check-environment \"" + reportPath + "\"");
            ChildInfo child;
            bool started = CreateProcess(python, command, IntPtr.Zero, IntPtr.Zero, true,
                CreateSuspended | CreateNoWindow, IntPtr.Zero, Root, ref startup, out child);
            int startError = Marshal.GetLastWin32Error();
            input.DisposeLocalCopyOfClientHandle();
            output.DisposeLocalCopyOfClientHandle();
            error.DisposeLocalCopyOfClientHandle();
            input.Close();
            if (!started) throw new Win32Exception(startError);

            using (var process = new SafeFileHandle(child.Process, true))
            using (var thread = new SafeFileHandle(child.Thread, true))
            {
                if (!AssignProcessToJobObject(job, process))
                {
                    int code = Marshal.GetLastWin32Error();
                    // This suspended child has not executed any Python code.
                    TerminateProcess(process, 1);
                    WaitForSingleObject(process, 2000);
                    throw new Win32Exception(code);
                }
                Task stdout;
                Task<string> stderr;
                int exitCode;
                try
                {
                    // Library diagnostics can arrive even after the probe writes its report.
                    stdout = Task.Factory.StartNew(() => output.CopyTo(Stream.Null),
                        TaskCreationOptions.LongRunning);
                    stderr = ReadTail(new StreamReader(error, Encoding.UTF8), 1500);
                    if (ResumeThread(thread) == uint.MaxValue) throw new Win32Exception();
                    const uint WaitTimeout = 258;
                    uint waited = WaitForSingleObject(process, ProbeTimeLeft(timer));
                    if (waited == WaitTimeout) return ProbeTimeout;
                    if (waited != 0 || !GetExitCodeProcess(process, out exitCode))
                        throw new Win32Exception();
                }
                finally { FinishProbe(job, process); }

                // Reap helpers before waiting for EOF on their inherited handles.
                try
                {
                    if (!Task.WaitAll(new Task[] { stdout, stderr }, ProbeTimeLeft(timer)))
                        return ProbeTimeout;
                    if (exitCode != 0)
                        return stderr.Result.Length > 0 ? stderr.Result :
                            "PsychoPy 运行失败，退出代码 " + exitCode + "。";
                    return ReadProbeReport(reportPath, out report);
                }
                catch (AggregateException)
                {
                    return "无法读取 PsychoPy 环境自检结果。";
                }
            }
        }
    }

    private static string RunPython(string python, bool checkOnly, out string report)
    {
        report = null;
        string script = Path.Combine(Root, "launch_local_psychopy.py");
        string arguments = "-B -E -s -X utf8 \"" + script + "\"";
        if (checkOnly) return RunProbe(python, arguments, out report);

        // A live experiment is not a probe: do not impose a deadline or job on it.
        var start = new ProcessStartInfo(python)
        {
            Arguments = arguments,
            WorkingDirectory = Root,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardError = true,
            StandardErrorEncoding = Encoding.UTF8
        };
        using (var process = Process.Start(start))
        {
            var errors = ReadTail(process.StandardError, 1500);
            process.WaitForExit();
            if (process.ExitCode == 0) return null;
            try
            {
                if (errors.Wait(2000) && errors.Result.Length > 0) return errors.Result;
            }
            catch (AggregateException) { }
            return "PsychoPy 运行失败，退出代码 " + process.ExitCode + "。";
        }
    }
}
