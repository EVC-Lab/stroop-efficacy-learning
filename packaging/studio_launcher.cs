using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class StudioLauncher
{
    private static readonly string Root = Path.Combine(
        Path.GetFullPath(Path.GetTempPath()), "EVC-Studio-" + Guid.NewGuid().ToString("N"));
    private const string Title = "Stroop 实验 · Studio 轻量版";

    [STAThread]
    private static int Main(string[] args)
    {
        bool reportOnly = args.Length == 1 && args[0] == "--build-info";
        bool checkOnly = args.Length > 0 && args[0] == "--check-environment";
        bool unpacked = false;
        try
        {
            // Python 自检按 UTF-8 读取重定向的错误信息，不沿用系统代码页。
            if (checkOnly || reportOnly)
                Console.SetError(new StreamWriter(Console.OpenStandardError(), new UTF8Encoding(false))
                    { AutoFlush = true });

            string json;
            using (var resource = Assembly.GetExecutingAssembly().GetManifestResourceStream("StudioPayload"))
            using (var zip = new ZipArchive(resource, ZipArchiveMode.Read))
            {
                using (var reader = new StreamReader(zip.GetEntry("build-info.json").Open(), Encoding.UTF8))
                    json = reader.ReadToEnd();
                if (reportOnly)
                {
                    byte[] bytes = Encoding.UTF8.GetBytes(json);
                    using (var stdout = Console.OpenStandardOutput())
                        stdout.Write(bytes, 0, bytes.Length);
                    return 0;
                }
                Directory.CreateDirectory(Root);
                unpacked = true;
                zip.ExtractToDirectory(Root);
            }
            var metadata = new JavaScriptSerializer().DeserializeObject(json)
                as System.Collections.Generic.Dictionary<string, object>;
            string version = (string)metadata["psychopy_version"];
            Version parsedVersion;
            if (!Version.TryParse(version, out parsedVersion))
                throw new InvalidDataException("程序包的 PsychoPy 版本无效。");

            string defaultPython = Path.Combine(
                Environment.GetEnvironmentVariable("STROOP_STUDIO_APPDATA_DIR") ??
                    Environment.GetEnvironmentVariable("APPDATA") ??
                    Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
                "psychopy4", ".python", version, "Scripts", "python.exe"
            );
            if (checkOnly)
            {
                string diagnostic = CheckPython(args.Length == 2 ? args[1] : defaultPython);
                if (diagnostic != null)
                    Console.Error.WriteLine(diagnostic);
                return diagnostic == null ? 0 : 1;
            }

            string python = defaultPython;
            string problem = CheckPython(python);
            while (problem != null)
            {
                if (MessageBox.Show(
                    "需要一个可用的 PsychoPy Studio " + version + " 环境。\n\n" + problem +
                    "\n\n点“确定”选择环境 Scripts 文件夹中的 python.exe。" +
                    "\n如果尚未初始化环境，请先打开 Studio，或下载完整 Bundle。",
                    Title, MessageBoxButtons.OKCancel, MessageBoxIcon.Information
                ) != DialogResult.OK)
                    return 0;

                using (var dialog = new OpenFileDialog())
                {
                    dialog.Title = "选择 PsychoPy Studio 环境的 python.exe";
                    dialog.Filter = "Python 解释器 (python.exe)|python.exe";
                    dialog.CheckFileExists = true;
                    if (dialog.ShowDialog() != DialogResult.OK)
                        return 0;
                    python = dialog.FileName;
                }
                problem = CheckPython(python);
            }

            string failure = RunPython(python, false);
            if (failure != null)
                throw new InvalidOperationException(failure);
            return 0;
        }
        catch (Exception error)
        {
            if (checkOnly || reportOnly)
                Console.Error.WriteLine(error.Message);
            else
                MessageBox.Show(error.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        finally
        {
            if (unpacked)
            {
                try { Directory.Delete(Root, true); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
        }
    }

    private static string CheckPython(string python)
    {
        if (!Path.IsPathRooted(python) ||
            !string.Equals(Path.GetFileName(python), "python.exe", StringComparison.OrdinalIgnoreCase) ||
            !File.Exists(python))
            return "未找到可用的 python.exe。\n" + python;
        try
        {
            return RunPython(python, true);
        }
        catch (Win32Exception error)
        {
            return error.Message;
        }
    }

    private static string RunPython(string python, bool checkOnly)
    {
        string script = Path.Combine(Root, "launch_studio.py");
        var start = new ProcessStartInfo(python)
        {
            Arguments = "-E -s -X utf8 \"" + script + "\"" + (checkOnly ? " --check-environment" : ""),
            WorkingDirectory = Root,
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardError = true,
            StandardErrorEncoding = Encoding.UTF8
        };
        using (var process = Process.Start(start))
        {
            var errors = process.StandardError.ReadToEndAsync();
            if (checkOnly && !process.WaitForExit(60000))
            {
                process.Kill();
                return "PsychoPy 环境检查超时。";
            }
            process.WaitForExit();
            if (process.ExitCode == 0)
                return null;
            string message = errors.GetAwaiter().GetResult().Trim();
            if (message.Length > 1500)
                message = message.Substring(message.Length - 1500);
            return message.Length > 0
                ? message
                : "PsychoPy 运行失败，退出代码 " + process.ExitCode + "。";
        }
    }
}
