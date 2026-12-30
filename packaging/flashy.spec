Name:           flashy
Version:        2.5.2
Release:        1%{?dist}
Summary:        Create bootable USB drives from Windows and Linux images
License:        LicenseRef-Flashy-1.0
URL:            https://kindde.de
Source0:        flashy-%{version}.tar.gz
BuildArch:      noarch
Requires:       python3 >= 3.8, python3-gobject, python3-bottle, gtk3, webkit2gtk4.1
Requires:       polkit, util-linux, dosfstools, exfatprogs, e2fsprogs
Recommends:     ntfsprogs, wimlib-utils, zstd, grub2-pc-modules
%global __brp_python_bytecompile %{nil}

%description
Flashy writes Windows and Linux images to USB drives, checks them before
writing and verifies the data afterwards.

%prep
%autosetup

%install
DESTDIR=%{buildroot} PREFIX=/usr ./install.sh --no-deps

%files
%license LICENSE
/usr/bin/flashy
/usr/lib/flashy
/usr/share/applications/de.kindde.flashy.desktop
/usr/share/icons/hicolor/*/apps/flashy.*
/usr/share/metainfo/de.kindde.flashy.metainfo.xml
/usr/share/polkit-1/actions/de.kindde.flashy.policy
