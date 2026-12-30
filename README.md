# Flashy: bootable USB drives for Windows and Linux

[![Tests](../../actions/workflows/tests.yml/badge.svg?branch=main)](../../actions/workflows/tests.yml)
[![Latest release](https://img.shields.io/badge/Latest%20Release-v2.5.2-ffd60a)](../../releases/latest)
[![License: Flashy License](https://img.shields.io/badge/License-Free%20to%20use-007ec6)](LICENSE)
![Platform: Windows and Linux](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux-555)
[![Support](https://img.shields.io/badge/Support-Buy%20Me%20a%20Coffee-ffd60a?logo=buymeacoffee&logoColor=white)](https://buymeacoffee.com/kindde.studio)

English · [Deutsch](README.de.md)

<img src="docs/logo.svg" width="128" alt="Flashy logo">

Flashy writes Windows and Linux images to USB drives and checks them before and after. Free of charge, with public source code.

| Flashy | Setup |
|:---:|:---:|
| <img src="docs/flashy-en.png" width="400" alt="Flashy with a Linux Mint image"> | <img src="docs/setup-en.png" width="400" alt="Setup with the terms of use"> |

## Features

- Create bootable USB drives from Windows 7 to 11 and from Linux images
- Write ISO, IMG, VHD, and ZIP, XZ, GZ, BZ2 and ZST without unpacking them first
- Support BIOS and UEFI, with and without Secure Boot
- Check before writing whether the image boots on Intel/AMD or ARM
- Compare the boot loader with this PC's Secure Boot revocation list (DBX and SBAT)
- Read the whole drive back after writing and compare it with the image
- Set up Windows 11 without the TPM check and without a Microsoft account
- Put a complete Windows on a USB drive that starts on other PCs (Windows To Go), with the internal disks switched off if you like
- Split Windows files over 4 GB automatically for FAT32
- Keep changes on Ubuntu and Debian drives (persistence)
- Repair drives with no name, no partition or a broken table
- Find bad blocks and drives with a fake capacity
- Back up USB drives as IMG or VHD, DVDs as ISO
- Window and terminal, in English and German

Built-in disks and the running system are never offered. USB hard drives only appear if you ask for them.

## Download

| System | File | |
|---|---|---|
| **Windows 10 and 11** | [Flashy-Setup-2.5.2.exe](../../releases/latest/download/Flashy-Setup-2.5.2.exe) | Setup with Start menu entry |
| Windows, no installation | [Flashy-2.5.2-portable.exe](../../releases/latest/download/Flashy-2.5.2-portable.exe) | One file, start it directly |
| **Linux, with a window** | [Flashy-Setup-2.5.2.run](../../releases/latest/download/Flashy-Setup-2.5.2.run) | Uses your package manager |
| Linux, no installation | [Flashy-2.5.2-x86_64.AppImage](../../releases/latest/download/Flashy-2.5.2-x86_64.AppImage) | One file for 64-bit PCs |
| Ubuntu, Debian, Mint, Pop!_OS | [flashy_2.5.2_all.deb](../../releases/latest/download/flashy_2.5.2_all.deb) | Package |
| Other distributions | [flashy-2.5.2.tar.gz](../../releases/latest/download/flashy-2.5.2.tar.gz) | Source with `install.sh` |

All versions are under [Releases](../../releases). The checksums are in `SHA256SUMS`.

## Install

### Windows

Start the setup, accept the terms of use, done. To remove Flashy, open “Apps” in the Windows settings.

Windows asks for administrator rights because writing a drive needs them. The files are not signed yet, so SmartScreen may show a warning.
If the WebView2 Runtime is missing, as on a fresh Windows 10, the setup offers to get it from Microsoft.

### Linux

```sh
sh Flashy-Setup-2.5.2.run
```

or with the package:

```sh
sudo apt install ./flashy_2.5.2_all.deb
```

or from the source archive:

```sh
tar xf flashy-2.5.2.tar.gz
cd flashy-2.5.2
sudo ./install.sh
```

or without installing anything, as an AppImage:

```sh
chmod +x Flashy-2.5.2-x86_64.AppImage
./Flashy-2.5.2-x86_64.AppImage
```

The AppImage brings its own window libraries. For writing it uses Python 3 and the drive tools of your system, and Flashy tells you if one is missing. In the terminal: `sudo ./Flashy-2.5.2-x86_64.AppImage write image.iso /dev/sdb`.

The setup and the script support apt, dnf, pacman, zypper, apk and xbps. Templates for RPM and AUR are in `packaging/`.

## Tested

Version 2.4.0 in virtual machines:

| Written on | Image | Result |
|---|---|---|
| Windows 11 | Windows 10 | starts with BIOS, UEFI and Secure Boot, Windows installed completely |
| Windows 10 | Windows 10 | starts with Secure Boot |
| Windows 10 | Linux Mint | starts with BIOS and Secure Boot |
| Linux Mint | Windows 10 | starts with Secure Boot |
| Linux Mint | Linux Mint | identical to the image |

Windows To Go, version 2.5.0 in virtual machines:

| Written on | Windows | Result |
|---|---|---|
| Linux Mint | Windows 10 Pro (MBR) | starts with BIOS, UEFI and Secure Boot |
| Linux Mint | Windows 11 Pro (GPT) | starts with UEFI and Secure Boot |
| Windows 11 | Windows 10 Pro (MBR) | starts with BIOS, UEFI and Secure Boot |
| Windows 11 | Windows 10 Pro (GPT) | starts with UEFI and Secure Boot |

**On a real PC:** Linux Mint stick written with Flashy, booted, and Linux Mint installed from it without problems.
A user reported Windows To Go with Tiny11 running from an external USB SSD on their own PC. On slow USB sticks, writing took about an hour and starting took very long.
Our own tests of Windows 10 and 11 ran in virtual machines.

**AppImage:** used in a Linux Mint virtual machine to write a drive that starts with BIOS and UEFI. On Arch Linux and Debian 12 only the window was tested.

Other distributions and more real PCs: [your report](../../issues) helps.

## Windows To Go

Pick a Windows ISO, choose “Windows To Go” and the edition. Flashy unpacks Windows onto the drive, and it starts from there on other PCs.

- Use a fast drive, best a USB SSD with 64 GB or more. The minimum depends on the edition, about 16 GB for Windows 10 and 21 GB for Windows 11.
- The internal disks of the PC stay switched off by default. You can turn this off before writing.
- The first start takes a while because Windows sets itself up.
- You need your own Windows license.

In the terminal: `sudo flashy write Win11.iso /dev/sdb --to-go "Windows 11 Pro"`, with `--internal-disks` to keep the internal disks available.

## In the terminal

```console
$ flashy list
/dev/sdb         57.3 GB  SanDisk Ultra  DATA

$ flashy info linuxmint-22.2-cinnamon-64bit.iso
$ sudo flashy write linuxmint-22.2-cinnamon-64bit.iso /dev/sdb
```

`sudo flashy repair /dev/sdb` resets a drive. `flashy write --help` shows all options.

<details>
<summary><b>DD mode or ISO mode?</b></summary>

| | DD | ISO |
|---|---|---|
| How | copies the image 1:1 to the drive | formats the drive, copies the files |
| Good for | almost all Linux images, Raspberry Pi | Windows, persistence |
| Drive afterwards | taken until you format it again | remaining space is usable |

Flashy picks the right mode itself.

</details>

<details>
<summary><b>Build it yourself</b></summary>

```sh
python3 usr/lib/flashy/run.py       # run from the source folder
python3 -m pytest tests -q          # needs no root and no drive
./build.sh                          # packages in dist/
packaging/appimage/build.sh RUNTIME # AppImage, on Ubuntu 26.04
.\Build-Windows.ps1                 # Flashy.exe and the setup, on Windows
```

Requirements: Python 3.8, GTK 3 with WebKit2GTK, polkit, util-linux, dosfstools.
Depending on the task: `ntfs-3g`, `exfatprogs`, `wimlib`, `zstd`, `udftools`, `grub` for i386-pc.

| File | Task |
|---|---|
| `job.py` | runs a job step by step |
| `rawio.py` | reads and writes the drive |
| `secureboot.py` | compares with the Secure Boot revocation list |
| `isoinfo.py`, `diskimage.py` | detect and read images |
| `platform_linux.py`, `platform_windows.py` | drives, partitions, mounting |
| `api.py`, `ui/` | window |
| `cli.py` | terminal |
| `installer/` | setup for Windows and Linux |

On Linux the window runs without root rights. Only the write job starts as a separate process through polkit.

</details>

## Help and contact

- Something does not work: [report a bug](../../issues/new/choose)
- Security: see [SECURITY.md](SECURITY.md)
- Mail: [kontakt.kindde@gmail.com](mailto:kontakt.kindde@gmail.com)
- Website: [kindde.de](https://kindde.de)
- Changes: [CHANGELOG.md](CHANGELOG.md)

## Support Flashy

Flashy is free. If it saved you some time, I am happy about a coffee.

[<img src="docs/coffee-en.svg" width="250" alt="Buy me a coffee">](https://buymeacoffee.com/kindde.studio)

A star on GitHub and a bug report help just as much.

## License

Flashy was made by Rayan K., [KindDE.de](https://kindde.de). It is free to use under the [Flashy License](LICENSE):

| Allowed | Not allowed |
|---|---|
| Use it for free, privately and at work | Sell it or charge for access |
| Share the unmodified version for free | Publish it under another name or as your own |
| Read the code and change it for yourself | Pass on modified versions |
| Propose changes as a pull request | Remove the author, the links or the license |

The full text in [LICENSE](LICENSE) applies. Bundled libraries: see `usr/share/doc/flashy/copyright`.
Windows is a trademark of Microsoft, Linux is a trademark of Linus Torvalds. Flashy is not affiliated with them.
