![DiskSprite — Windows 11 and Android](assets/readme-banner.svg)

<p align="center">
  <strong><a href="https://github.com/Kabifff/disksprite/releases/latest">Latest release</a></strong> &nbsp; · &nbsp;
  <a href="#downloads">Downloads</a> &nbsp; · &nbsp;
  <a href="#moving-and-restoring-folders-on-windows">Folder moves</a> &nbsp; · &nbsp;
  <a href="#recovery-after-an-interruption">Recovery</a> &nbsp; · &nbsp;
  <a href="#themes-and-artwork">Themes and artwork</a>
</p>

**DiskSprite** is a retro-futuristic drive manager for Windows 11. Find space hogs, clean up files, optimize drives and move program folders with NTFS junctions. On Android, scan for large files, junk and APKs.

## Downloads

| Platform | Download | Choose this if you want to… |
| :--- | :--- | :--- |
| Windows 11 | [Installer](https://github.com/Kabifff/disksprite/releases/latest/download/DiskSprite-Setup.exe) | Install DiskSprite on your PC. |
| Windows 11 | [Portable app](https://github.com/Kabifff/disksprite/releases/latest/download/DiskSprite.exe) | Run DiskSprite without an installer. |
| Android | [Android APK](https://github.com/Kabifff/disksprite/releases/latest/download/DiskSprite-Android.apk) | Check storage on your phone or tablet. |

[SHA-256 checksums](https://github.com/Kabifff/disksprite/releases/latest/download/SHA256SUMS.txt) · [All releases and notes](https://github.com/Kabifff/disksprite/releases)

## Moving and restoring folders on Windows

DiskSprite calls moving a folder **warping**. An NTFS junction at the original path points programs to the new location.

> [!IMPORTANT]
> Close programs that write to either folder and make room for **both copies**. DiskSprite keeps a rollback copy after a move or restore. If you run from source, use Python 3.12 or later.

### What happens during a move

1. **Check the paths.** DiskSprite rejects overlapping destinations and junctions inside the folder tree.
2. **Copy the folder.** Robocopy preserves data, attributes, timestamps and discretionary permissions. It skips owner and audit metadata.
3. **Verify the copy.** DiskSprite checks the copied paths and file contents before switching to the new location.

### After a move or restore

A move keeps the original folder as a rollback copy. A restore keeps the former target. Check the path DiskSprite shows when the operation finishes, compare any late changes and verify the files before you manually remove the backup.

## Recovery after an interruption

> [!WARNING]
> **Preserve all copies. Never delete a folder through its junction.**

Open `warped_folders.pending.json` next to `warped_folders.json` in the working directory. The pending file lists the source, target and rollback paths.

| Interrupted operation | What to check |
| :--- | :--- |
| **Forward move** | If the source is missing, rename the rollback folder back to the original source name. |
| **Restore** | The target still holds the files. Look for the temporary junction under the rollback name with `.junction` appended. |

Reconcile the junction with the records in `warped_folders.json` before archiving the pending file.

## Themes and artwork

<img src="assets/icon.png" align="right" width="96" alt="DiskSprite’s ringed planet mascot">

The default **Atomic Age** theme brings dusty 1950s colors to Windows and Android. Prefer the terminal look? The original terminal themes are still in the theme menu.

To redraw the [mascot](assets/icon.svg) and export every Windows and Android icon size, install Pillow and `rsvg-convert` (librsvg), then run [the icon generator](make_icon.py) from the repository root.

```bash
python make_icon.py
```

### Bundled fonts

| Typeface | License |
| :--- | :--- |
| Jost | [SIL Open Font License](assets/fonts/Jost-OFL.txt) |
| Courier Prime | [SIL Open Font License](assets/fonts/CourierPrime-OFL.txt) |
| Yellowtail | [Apache License 2.0](assets/fonts/Yellowtail-LICENSE.txt) |

[Project license](LICENSE) · [Font files and licenses](assets/fonts)
