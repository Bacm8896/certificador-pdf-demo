// Instalador y desinstalador del Certificador PDF (por usuario, sin administrador ni Internet).
// Con el recurso "app.zip" instala; compilado sin él es Desinstalar.exe.
// Opciones: /S = sin ventanas.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

static class Programa
{
    const string Nombre = "Certificador PDF";
    const string Clave = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\CertificadorPDF";
    static readonly string Destino = Path.Combine(Environment.GetFolderPath(
        Environment.SpecialFolder.LocalApplicationData), "Programs", Nombre);
    static bool silencioso;

    static string Version { get {
        Version v = Assembly.GetExecutingAssembly().GetName().Version;
        return v.Major + "." + v.Minor + "." + v.Build; } }

    static string[] Accesos { get { return new string[] {
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), Nombre + ".lnk"),
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), Nombre + ".lnk"),
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), Nombre + " - Guía de uso.lnk") }; } }

    [STAThread]
    static int Main(string[] args)
    {
        silencioso = Array.IndexOf(args, "/S") >= 0;
        Application.EnableVisualStyles();
        try
        {
            using (Stream zip = Assembly.GetExecutingAssembly().GetManifestResourceStream("app.zip"))
                return zip != null ? Instalar(zip) : Desinstalar(args);
        }
        catch (Exception e)
        {
            Avisar("No se pudo completar la operación:\n\n" + e.Message, MessageBoxIcon.Error);
            return 1;
        }
    }

    static int Instalar(Stream zip)
    {
        if (!Environment.Is64BitOperatingSystem)
            throw new Exception("Se necesita Windows de 64 bits.");
        bool actualiza = Directory.Exists(Destino);
        if (!Preguntar((actualiza ? "Se actualizará " : "Se instalará ") + Nombre + " " + Version +
                " para este usuario de Windows.\n\nNo necesita Internet ni permisos de administrador. ¿Continuar?"))
            return 2;
        if (!EsperarCierre()) return 2;

        string nuevo = Destino + ".n", viejo = Destino + ".v";
        Borrar(nuevo); Borrar(viejo);
        try { ConProgreso(delegate(Action<int> avance) { Extraer(zip, nuevo, avance); }); }
        catch { try { Borrar(nuevo); } catch { } throw; }
        // La versión anterior solo se reemplaza cuando la nueva está completa en disco.
        if (actualiza) Directory.Move(Destino, viejo);
        try { Directory.Move(nuevo, Destino); }
        catch { if (actualiza) Directory.Move(viejo, Destino); throw; }
        try { Borrar(viejo); } catch { }

        foreach (string lnk in Accesos) CrearAcceso(lnk, lnk == Accesos[2]);
        using (RegistryKey k = Registry.CurrentUser.CreateSubKey(Clave))
        {
            k.SetValue("DisplayName", Nombre);
            k.SetValue("DisplayVersion", Version);
            k.SetValue("Publisher", "Byron Andrés Carvajal Mosquera");
            k.SetValue("DisplayIcon", Path.Combine(Destino, "icono.ico"));
            k.SetValue("InstallLocation", Destino);
            k.SetValue("UninstallString", "\"" + Path.Combine(Destino, "Desinstalar.exe") + "\"");
            k.SetValue("NoModify", 1); k.SetValue("NoRepair", 1);
        }
        if (!silencioso && MessageBox.Show("Instalación terminada. Quedó un acceso directo «" + Nombre +
                "» en el escritorio y en el menú Inicio.\n\n¿Abrir la aplicación ahora?", Nombre,
                MessageBoxButtons.YesNo, MessageBoxIcon.Information) == DialogResult.Yes)
            Process.Start(Accesos[1]);
        return 0;
    }

    static int Desinstalar(string[] args)
    {
        string propio = Assembly.GetExecutingAssembly().Location;
        if (propio.StartsWith(Destino + "\\", StringComparison.OrdinalIgnoreCase))
        {
            // Un .exe no puede borrarse a sí mismo: continúa desde una copia en la carpeta temporal.
            if (!Preguntar("¿Desinstalar " + Nombre + " de este usuario?")) return 2;
            string copia = Path.Combine(Path.GetTempPath(), "Desinstalar_Certificador_PDF.exe");
            File.Copy(propio, copia, true);
            ProcessStartInfo p = new ProcessStartInfo(copia, "/copia" + (silencioso ? " /S" : ""));
            p.UseShellExecute = false; p.WorkingDirectory = Path.GetTempPath();
            Process.Start(p);
            return 0;
        }
        if (Array.IndexOf(args, "/copia") < 0) return 2;
        Thread.Sleep(1500); // que termine el proceso original
        if (!EsperarCierre()) return 2;
        Borrar(Destino);
        foreach (string lnk in Accesos) if (File.Exists(lnk)) File.Delete(lnk);
        Registry.CurrentUser.DeleteSubKeyTree(Clave, false);
        Avisar(Nombre + " se desinstaló.", MessageBoxIcon.Information);
        return 0;
    }

    // No se cierra la app a la fuerza: podría haber un lote sin descargar.
    static bool EsperarCierre()
    {
        while (EnUso())
        {
            if (silencioso) throw new Exception("La aplicación está abierta.");
            if (MessageBox.Show(Nombre + " está abierto. Descargue su lote, cierre la ventana negra " +
                    "de la aplicación y pulse Reintentar.", Nombre, MessageBoxButtons.RetryCancel,
                    MessageBoxIcon.Warning) != DialogResult.Retry) return false;
        }
        return true;
    }

    static bool EnUso()
    {
        string exe = Path.Combine(Destino, "python", "python.exe");
        foreach (Process p in Process.GetProcessesByName("python"))
            try { if (string.Equals(p.MainModule.FileName, exe, StringComparison.OrdinalIgnoreCase)) return true; }
            catch { } // proceso de otro usuario o ya terminado
        return false;
    }

    static void Extraer(Stream origen, string carpeta, Action<int> avance)
    {
        string raiz = Path.GetFullPath(carpeta) + "\\";
        using (ZipArchive z = new ZipArchive(origen, ZipArchiveMode.Read))
        {
            int n = 0;
            foreach (ZipArchiveEntry e in z.Entries)
            {
                string ruta = Path.GetFullPath(Path.Combine(raiz, e.FullName));
                if (!ruta.StartsWith(raiz, StringComparison.OrdinalIgnoreCase)) throw new Exception("Paquete no válido.");
                Directory.CreateDirectory(Path.GetDirectoryName(ruta));
                e.ExtractToFile(ruta);
                avance(++n * 100 / z.Entries.Count);
            }
        }
    }

    static void ConProgreso(Action<Action<int>> tarea)
    {
        if (silencioso) { tarea(delegate(int _) { }); return; }
        Exception error = null; bool listo = false;
        using (Form f = new Form())
        {
            f.Text = Nombre; f.ClientSize = new Size(420, 90); f.ControlBox = false;
            f.FormBorderStyle = FormBorderStyle.FixedDialog; f.StartPosition = FormStartPosition.CenterScreen;
            Label l = new Label(); l.Text = "Instalando… puede tardar unos minutos."; l.SetBounds(15, 15, 390, 20);
            ProgressBar b = new ProgressBar(); b.SetBounds(15, 42, 390, 25);
            f.Controls.Add(l); f.Controls.Add(b);
            f.FormClosing += delegate(object s, FormClosingEventArgs a) {
                if (!listo && a.CloseReason == CloseReason.UserClosing) a.Cancel = true; };
            f.Shown += delegate {
                Thread t = new Thread(delegate() {
                    int ultimo = -1;
                    try { tarea(delegate(int v) { if (v != ultimo) { ultimo = v;
                        f.BeginInvoke((Action)delegate { b.Value = v; }); } }); }
                    catch (Exception e) { error = e; }
                    f.BeginInvoke((Action)delegate { listo = true; f.Close(); });
                });
                t.IsBackground = true; t.Start(); };
            f.ShowDialog();
        }
        if (error != null) throw new Exception(error.Message, error);
    }

    static void CrearAcceso(string lnk, bool guia)
    {
        dynamic sh = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic a = sh.CreateShortcut(lnk);
        a.TargetPath = guia ? Path.Combine(Destino, "Guia_de_uso.html") : Path.Combine(Destino, "python", "python.exe");
        if (!guia) a.Arguments = "\"" + Path.Combine(Destino, "lanzador.py") + "\"";
        a.WorkingDirectory = Destino;
        a.IconLocation = Path.Combine(Destino, "icono.ico");
        a.Description = "Sellos de certificación de documentos PDF en lote";
        a.Save();
    }

    static void Borrar(string d) { if (Directory.Exists(d)) Directory.Delete(d, true); }
    static bool Preguntar(string t) { return silencioso || MessageBox.Show(t, Nombre,
        MessageBoxButtons.OKCancel, MessageBoxIcon.Question) == DialogResult.OK; }
    static void Avisar(string t, MessageBoxIcon i) {
        if (silencioso) Console.Error.WriteLine(t); else MessageBox.Show(t, Nombre, MessageBoxButtons.OK, i); }
}
