%{!?pkg_version:%define pkg_version 1.5.0}
%{!?app_id:%define app_id io.github.airoine.BrotherCenter}

Name:           brother-center
Version:        %{pkg_version}
Release:        1%{?dist}
Summary:        All-in-one GTK 4 utility for Brother printers on Linux

License:        GPL-3.0-or-later
URL:            https://github.com/airoine/brother-center
Source0:        %{name}-%{version}.tar.gz

BuildArch:      noarch
BuildRequires:  python3-devel
BuildRequires:  desktop-file-utils

Requires:       python3 >= 3.10
Requires:       python3-gobject
Requires:       gtk4
Requires:       libadwaita
Requires:       python3-cups
Requires:       python3-pillow
Requires:       cups-ipptool
Requires:       sane-backends
Requires:       sane-airscan
Recommends:     cups
Suggests:       ocrmypdf
Suggests:       tesseract

%description
Brother Center brings together in a native GTK 4 / Libadwaita interface:
- real-time toner/ink levels, printer icon, trays, and optional RFC 3805
  SNMP page counters & maintenance units (drums, belt, fuser, waste box);
- document printing (PDF, images, text) with N-up, dynamic tray selection,
  and desktop "Open With" integration;
- flatbed and multi-page ADF scanning with quick profiles, page reordering,
  cropping, optional OCR PDF export, and ID Card / duplex photocopying;
- CUPS print queue management, desktop notifications, built-in stdio MCP
  server for AI agents (brother-center-mcp), and multilingual UI
  (English, French, Spanish, German) following system locale.

%prep
%setup -q -n %{name}-%{version}

%build
# Pure Python application — nothing to compile.

%install
install -d %{buildroot}%{_bindir}
install -d %{buildroot}%{_datadir}/%{name}
install -d %{buildroot}%{_datadir}/applications
install -d %{buildroot}%{_datadir}/icons/hicolor/scalable/apps

cp -r brother_center %{buildroot}%{_datadir}/%{name}/
find %{buildroot}%{_datadir}/%{name} -name "__pycache__" -type d -exec rm -rf {} +

install -m 0755 bin/brother-center %{buildroot}%{_bindir}/brother-center
install -m 0755 bin/brother-center-mcp %{buildroot}%{_bindir}/brother-center-mcp
install -m 0644 data/brother-center.desktop %{buildroot}%{_datadir}/applications/%{app_id}.desktop
install -m 0644 data/brother-center.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/%{app_id}.svg

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/%{app_id}.desktop

%files
%license LICENSE
%doc README.md
%{_bindir}/brother-center
%{_bindir}/brother-center-mcp
%{_datadir}/%{name}
%{_datadir}/applications/%{app_id}.desktop
%{_datadir}/icons/hicolor/scalable/apps/%{app_id}.svg

%changelog
* Tue Dec 29 2026 airoine <airoine@users.noreply.github.com> - 1.5.0-1
- Add guided manual 2-sided ADF scanning with automatic front/back page interleaving
- Add PDF export quality dialog with Balanced, Original, and adaptive Compact (< 2 MB) compression + Open folder toast button
- Add reversible Clean Document filter, clipboard image copy (Ctrl+C), global keyboard shortcuts, and built-in stdio MCP server (brother-center-mcp) for AI agents

* Tue Dec 29 2026 airoine <airoine@users.noreply.github.com> - 1.4.0-1
- Redesign all 4 tabs into a compact 2-column control center with fixed bottom Scan/Print/Export/Save footers
- Add segmented 1-click controls, collapsible advanced options, preview zoom, multi-page thumbnail strip, header status badge, top error banner, and Appearance selector (Auto / Light / Dark)
- Prefer stable direct AirScan/eSCL URIs over ephemeral e0/w1 indices with automatic stale-device recovery

* Mon Dec 21 2026 airoine <airoine@users.noreply.github.com> - 1.3.1-1
- Add native Fedora / GNOME RPM packaging and multi-distro font lookup
