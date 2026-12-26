using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text.RegularExpressions;
using System.Windows.Forms;

[assembly: AssemblyTitle("Sayso Setup")]
[assembly: AssemblyProduct("Sayso")]

internal static class SaysoSetup
{
    [STAThread]
    private static int Main(string[] args)
    {
        string[] setupOptions = args.TakeWhile(arg => arg != "--").ToArray();
        try
        {
            var arguments = new List<string>(args);
            if (!setupOptions.Any(arg => arg == "--installto"
                || arg.StartsWith("--installto=", StringComparison.Ordinal)
                || arg.StartsWith("-t", StringComparison.Ordinal)))
            {
                string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                if (String.IsNullOrEmpty(localAppData))
                    throw new IOException("Windows could not find your Local AppData folder.");

                arguments.InsertRange(0, new[] { "--installto", Path.Combine(localAppData, "Programs", "Sayso") });
            }

            return RunInstaller(String.Join(" ", arguments.Select(QuoteArgument)));
        }
        catch (Exception error)
        {
            if (!(error is IOException || error is UnauthorizedAccessException || error is Win32Exception))
                throw;

            if (!setupOptions.Contains("--silent") && !setupOptions.Contains("-s"))
                MessageBox.Show(error.Message, "Sayso Setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    private static int RunInstaller(string arguments)
    {
        string directory = Path.Combine(Path.GetTempPath(), "SaysoSetup-" + Guid.NewGuid().ToString("N"));
        string setupPath = Path.Combine(directory, "Setup.exe");
        Directory.CreateDirectory(directory);
        try
        {
            using (Stream payload = Assembly.GetExecutingAssembly().GetManifestResourceStream("VelopackSetup"))
            using (FileStream setup = new FileStream(setupPath, FileMode.CreateNew, FileAccess.Write))
            {
                payload.CopyTo(setup);
            }

            var startInfo = new ProcessStartInfo(setupPath, arguments) { UseShellExecute = false };
            using (Process installer = Process.Start(startInfo))
            {
                installer.WaitForExit();
                return installer.ExitCode;
            }
        }
        finally
        {
            try
            {
                File.Delete(setupPath);
                Directory.Delete(directory);
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }

    private static string QuoteArgument(string argument)
    {
        // Windows doubles backslashes before a literal quote or the closing quote.
        return "\"" + Regex.Replace(argument, @"(\\*)(""|\z)", match =>
            match.Groups[1].Value + match.Groups[1].Value +
            (match.Groups[2].Value == "\"" ? "\\\"" : "")) + "\"";
    }
}
