# The Windows folder dialog (IFileOpenDialog with FOS_PICKFOLDERS), for the app's "Add workspace".
# Run with -STA. The start folder comes in CUSE_PICK_START; the chosen path is written to stdout,
# nothing when cancelled. A hidden topmost window owns the dialog so it opens over the app.
$ErrorActionPreference = "Stop"
Add-Type -ReferencedAssemblies System.Windows.Forms -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Windows.Forms;
public static class CusePick {
  [ComImport, Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7")] class FileOpenDialog {}
  [ComImport, Guid("42f85136-db7e-439c-85f1-e4075d135fc8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IFileDialog {
    [PreserveSig] int Show(IntPtr parent);
    void SetFileTypes(uint n, IntPtr spec); void SetFileTypeIndex(uint i); void GetFileTypeIndex(out uint i);
    void Advise(IntPtr sink, out uint cookie); void Unadvise(uint cookie);
    void SetOptions(uint fos); void GetOptions(out uint fos);
    void SetDefaultFolder(IShellItem item); void SetFolder(IShellItem item);
    void GetFolder(out IShellItem item); void GetCurrentSelection(out IShellItem item);
    void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string name); void GetFileName(out IntPtr name);
    void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string title);
    void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string text);
    void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string label);
    void GetResult(out IShellItem item);
  }
  [ComImport, Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IShellItem {
    void BindToHandler(IntPtr pbc, ref Guid bhid, ref Guid riid, out IntPtr ppv);
    void GetParent(out IShellItem parent);
    void GetDisplayName(uint sigdn, [MarshalAs(UnmanagedType.LPWStr)] out string name);
  }
  [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
  static extern void SHCreateItemFromParsingName(string path, IntPtr pbc, [In] ref Guid riid, out IShellItem item);
  public static string Pick(string start) {
    var d = (IFileDialog)new FileOpenDialog();
    d.SetOptions(0x20 | 0x40 | 0x800);                 // pick folders, file system only, must exist
    d.SetTitle("Choose the working folder");
    if (!string.IsNullOrEmpty(start) && System.IO.Directory.Exists(start)) {
      Guid iid = typeof(IShellItem).GUID; IShellItem item;
      try { SHCreateItemFromParsingName(start, IntPtr.Zero, ref iid, out item); d.SetFolder(item); } catch {}
    }
    using (var owner = new Form { TopMost = true, ShowInTaskbar = false, Opacity = 0, StartPosition = FormStartPosition.CenterScreen }) {
      owner.Show(); owner.Activate();
      if (d.Show(owner.Handle) != 0) return "";
    }
    IShellItem result; d.GetResult(out result);
    string path; result.GetDisplayName(0x80058000, out path);   // SIGDN_FILESYSPATH
    return path;
  }
}
"@
if ($env:CUSE_PICK_CHECK) { "ok"; exit 0 }   # compile only (packaging/check_server.py)
[Console]::OutputEncoding = [Text.Encoding]::UTF8
[Console]::Out.Write([CusePick]::Pick($env:CUSE_PICK_START))
