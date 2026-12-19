using System;
using System.IO;
using System.Diagnostics;
using System.Reflection;
using System.Windows.Forms;
class Setup {
    [STAThread] static int Main() {
        string tmp = Path.Combine(Path.GetTempPath(), "Freefall-" + Guid.NewGuid().ToString("N"));
        try {
            Directory.CreateDirectory(tmp);
            foreach (string name in new[]{"setup22.py", "payload.zip"}) {
                using (var src = Assembly.GetExecutingAssembly().GetManifestResourceStream(name))
                using (var dst = File.Create(Path.Combine(tmp,name))) src.CopyTo(dst);
            }
            string python = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Programs\Python\Python312\python.exe");
            string opts = "";
            if (!File.Exists(python)) { python = "py.exe"; opts = "-3.12 "; }
            var info = new ProcessStartInfo(python, opts + "-I setup22.py payload.zip");
            info.WorkingDirectory = tmp;
            info.UseShellExecute = false;
            info.CreateNoWindow = true;
            using (var p = Process.Start(info)) {
                p.WaitForExit();
                if (p.ExitCode != 0) throw new Exception("Проверьте установку Python 3.12 x64 с Tcl/Tk.");
            }
            return 0;
        } catch (Exception e) {
            MessageBox.Show("Для установки требуется Python 3.12 x64 с Tcl/Tk.\n" + e.Message, "Freefall v30");
            return 1;
        } finally {
            foreach (string name in new[]{"setup22.py", "payload.zip"}) File.Delete(Path.Combine(tmp,name));
            if (Directory.Exists(tmp)) Directory.Delete(tmp);
        }
    }
}