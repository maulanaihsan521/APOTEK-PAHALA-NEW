using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("Apotek Pahala Desktop")]
[assembly: AssemblyCompany("Tim Capstone Apotek Pahala")]
[assembly: AssemblyProduct("Apotek Pahala Desktop")]

class Launcher {
    [STAThread]
    static void Main() {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        try {
            var start = new ProcessStartInfo(Path.Combine(root, @"runtime\pythonw.exe"), "-B bootstrap.py");
            start.WorkingDirectory = root;
            start.UseShellExecute = false;
            Process.Start(start);
        } catch (Exception e) {
            MessageBox.Show("Aplikasi tidak dapat dibuka. Perbaiki instalasi Apotek Pahala.\n" + e.Message, "Apotek Pahala");
        }
    }
}
