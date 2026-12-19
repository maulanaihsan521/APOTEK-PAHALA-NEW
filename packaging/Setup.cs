using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Security.Cryptography;
using System.Windows.Forms;

[assembly: AssemblyTitle("Pemasang Apotek Pahala Desktop")]
[assembly: AssemblyCompany("Tim Capstone Apotek Pahala")]
[assembly: AssemblyProduct("Apotek Pahala Desktop")]

internal sealed class Setup : Form
{
    const string TitleText = "Pemasangan Apotek Pahala";
    readonly Button install = new Button();
    readonly Button cancel = new Button();
    readonly Label status = new Label();
    bool busy;
    int result = 1602;

    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length == 1 && args[0] == "--verify")
        {
            try { return RunPackage(false); }
            catch { return 1; }
        }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        using (var form = new Setup())
        {
            Application.Run(form);
            return form.result;
        }
    }

    static Stream Resource(string name)
    {
        var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(name);
        if (stream == null) throw new InvalidDataException("Paket pemasangan tidak lengkap.");
        return stream;
    }

    static int RunPackage(bool installNow)
    {
        string dir = Path.Combine(Path.GetTempPath(), "ApotekPahala-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(dir);
        string file = Path.Combine(dir, "ApotekPahala-" + Package.Version + "-x64.msi");
        try
        {
            using (var output = new FileStream(file, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            using (var input = Resource("Package.msi"))
                input.CopyTo(output);
            using (var stored = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.Read))
            using (var sha = SHA256.Create())
            {
                string digest = BitConverter.ToString(sha.ComputeHash(stored)).Replace("-", "");
                if (!String.Equals(digest, Package.Sha256, StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("Paket rusak. Salin ulang file pemasang.");
                if (!installNow) return 0;

                var start = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"msiexec.exe"),
                    "/i \"" + file + "\" /qb /norestart");
                start.WorkingDirectory = dir;
                start.UseShellExecute = false;
                using (var msi = Process.Start(start))
                {
                    msi.WaitForExit();
                    return msi.ExitCode;
                }
            }
        }
        finally
        {
            try { File.Delete(file); Directory.Delete(dir); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }

    public Setup()
    {
        Text = TitleText;
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Font = new Font("Segoe UI", 10F);
        AutoScaleDimensions = new SizeF(96,96);
        AutoScaleMode = AutoScaleMode.Dpi;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        ClientSize = new Size(516,275);
        StartPosition = FormStartPosition.CenterScreen;
        MinimizeBox = false;
        MaximizeBox = false;
        BackColor = Color.White;
        ForeColor = Color.FromArgb(22,49,66);
        var logo = new PictureBox { Bounds = new Rectangle(26,28,60,60), SizeMode = PictureBoxSizeMode.Zoom };
        using (var input = Resource("Logo.png"))
        using (var image = Image.FromStream(input))
            logo.Image = new Bitmap(image);
        Controls.Add(logo);
        Controls.Add(new Label { Bounds = new Rectangle(100,22,390,40), Text = "Apotek Pahala Desktop",
            Font = new Font("Segoe UI", 18F, FontStyle.Bold), TextAlign = ContentAlignment.MiddleLeft });
        Controls.Add(new Label { Bounds = new Rectangle(102,63,390,26),
            ForeColor = Color.FromArgb(0,122,99), Text = "Versi " + Package.Version + "    ·    Windows 64-bit" });
        status.Bounds = new Rectangle(28,113,460,79);
        status.Text = "Tutup Apotek Pahala jika sedang berjalan. Klik Pasang untuk memasang aplikasi pada akun Windows ini.";
        Controls.Add(status);
        var footer = new Panel { Bounds = new Rectangle(0,201,516,74), BackColor = Color.FromArgb(243,248,247) };
        cancel.Bounds = new Rectangle(260,17,105,40);
        cancel.Text = "Batal";
        cancel.FlatStyle = FlatStyle.Flat;
        cancel.FlatAppearance.BorderColor = Color.FromArgb(189,208,208);
        cancel.BackColor = Color.White;
        cancel.Click += delegate { Close(); };
        install.Bounds = new Rectangle(377,17,111,40);
        install.Text = "Pasang";
        install.BackColor = Color.FromArgb(4,122,101);
        install.ForeColor = Color.White;
        install.FlatStyle = FlatStyle.Flat;
        install.FlatAppearance.BorderSize = 0;
        install.Click += BeginInstall;
        footer.Controls.Add(cancel);
        footer.Controls.Add(install);
        Controls.Add(footer);
        CancelButton = cancel;
        FormClosing += (s,e) => { if (busy) e.Cancel = true; };
    }

    void BeginInstall(object sender, EventArgs args)
    {
        if (busy) return;
        busy = true;
        install.Enabled = cancel.Enabled = false;
        status.Text = "Memeriksa paket dan menjalankan Windows Installer…";
        var worker = new BackgroundWorker();
        worker.DoWork += (s,e) => { e.Result = RunPackage(true); };
        worker.RunWorkerCompleted += (s,e) =>
        {
            busy = false;
            result = e.Error == null ? (int)e.Result : 1603;
            cancel.Enabled = true;
            cancel.Text = "Tutup";
            if (result == 0 || result == 3010)
            {
                install.Visible = false;
                cancel.Left = install.Left;
                status.Text = result == 0 ? "Pemasangan selesai. Buka Apotek Pahala Desktop melalui menu Start atau ikon di desktop."
                                          : "Pemasangan selesai. Mulai ulang Windows untuk menerapkan perubahan.";
            }
            else
            {
                install.Enabled = true;
                install.Text = "Coba lagi";
                status.Text = e.Error != null ? e.Error.Message :
                    result == 1602 ? "Pemasangan dibatalkan." :
                    result == 1618 ? "Tunggu hingga pemasangan lain selesai, lalu coba lagi." :
                    "Pemasangan gagal (kode " + result + "). Tutup aplikasi lalu coba lagi.";
            }
            worker.Dispose();
        };
        worker.RunWorkerAsync();
    }
}
