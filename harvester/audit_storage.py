"""Read-only Windows privacy checks for opt-in audit storage."""
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

_ACL = r"""
$ErrorActionPreference = 'Stop'
$path = $env:SH_AUDIT_LOCATION
$drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($path))
if ($drive.DriveType -ne 'Fixed' -or $drive.DriveFormat -ne 'NTFS') {exit 1}
$acl = [IO.Directory]::GetAccessControl($path)
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$type = [Security.Principal.SecurityIdentifier]
if ($acl.GetOwner($type).Value -ne $sid -or !$acl.AreAccessRulesProtected) {exit 2}
$own = $false
foreach ($r in $acl.GetAccessRules($true,$true,$type)) {
    if ($r.AccessControlType -ne 'Allow') {exit 3}
    if ($r.IdentityReference.Value -notin @($sid,'S-1-5-18','S-1-5-32-544')) {exit 4}
    if ($r.IdentityReference.Value -eq $sid -and $r.FileSystemRights -eq 'FullControl' -and
        [int]$r.InheritanceFlags -eq 3 -and [int]$r.PropagationFlags -eq 0) {$own=$true}
}
if (!$own) {exit 5}
"""


def check_private(directory: Path) -> None:
    if sys.platform != "win32":
        raise ValueError("local Windows path required")
    if not directory.is_absolute() or directory.drive.startswith("\\"):
        raise ValueError("local Windows path required")
    if not directory.is_dir() or ".." in directory.parts or directory.parent == directory:
        raise ValueError("invalid directory")
    for item in (directory, *directory.parents):
        if item.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("linked path")
        if item.name.lower().startswith(("onedrive", "dropbox", "google drive", "icloud", "box sync")):
            raise ValueError("sync path")
    for name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        if os.getenv(name) and directory.is_relative_to(Path(os.environ[name])):
            raise ValueError("sync path")
    if shutil.disk_usage(directory).free < 2**30:
        raise ValueError("under 1 GiB free")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", _ACL],
                   env={**os.environ, "SH_AUDIT_LOCATION": str(directory)},
                   capture_output=True, check=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
