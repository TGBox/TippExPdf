# TippExPdf

A python based GUI App for altering PDF files.

## Voraussetzungen

- Python 3.11+
- [uv](https://docs.astral.sh/uv/)
- Qt 6 (wird automatisch über uv installiert)

## Setup & Ausführung

```bash
uv sync

# GUI starten
uv run main
# oder:
uv run TippExPdf

# Tests ausführen
uv run test

# Standalone-Exe mit PyInstaller bauen
uv run build
```

## Funktionen

- PDF öffnen (Menü, `Strg+O`, Drag & Drop oder als Startparameter)
- Seitenliste mit Vorschaubildern und Seitenvorschau mit Zoom
- Speichern und „Speichern unter“ ohne Neukomprimierung von Bildern und Schriften. Das
  erste Speichern fragt immer nach einem Dateinamen (Vorschlag: `name-angepasst.pdf`),
  damit das Original nicht versehentlich überschrieben wird.
- **Überdecken** (`Strg+1`): Bereich mit einer frei wählbaren Farbe übermalen. Der Text
  darunter bleibt in der Datei erhalten und kann z. B. noch kopiert werden.
- **Text löschen** (`Strg+2`): Text im markierten Bereich endgültig aus der Datei entfernen.
  Bilder und Grafiken bleiben unverändert.
- **Text ändern** (`Strg+3`): Wort anklicken oder mehrere Wörter einer Zeile markieren und
  neuen Text eingeben. Der neue Text bekommt Größe, Farbe und Grundlinie des alten. Als
  Schrift wird die im PDF eingebettete verwendet. Fehlen ihr Zeichen (häufig bei
  Teilschriften), nimmt die App die gleichnamige installierte Schrift, sonst eine ähnliche
  Standardschrift. Der Rest der Zeile rückt passend nach links oder rechts.
- **Verschieben** (`Strg+4`): Text markieren und mit der Maus ziehen oder mit den Pfeiltasten
  verschieben (1 pt, mit Umschalt 10 pt). Die Zeichen werden unverändert mit ihrer
  Originalschrift verschoben. Pinke Hilfslinien zeigen, wenn die Grundlinie, die linke oder
  die rechte Kante mit anderem Text auf der Seite übereinstimmt. Der Bezugstext ist dabei pink
  umrandet. Beim Ziehen rastet der Text dort ein; mit gedrückter `Strg`-Taste lässt er sich frei
  verschieben. Text im sichtbaren Ausschnitt hat Vorrang. Passt dort nichts, zählt auch Text
  außerhalb; ein Schild am Rand nennt ihn dann. Fußnotenziffern sind keine Bezugspunkte.
- Markieren per Mausziehen oder Klick auf ein Wort. „Am Text ausrichten“ passt die Markierung
  an die berührten Wörter an.
- Rückgängig (`Strg+Z`) und Wiederholen (`Strg+Y`), Nachfrage bei ungespeicherten Änderungen
- Symbole in Menüs und Werkzeugleiste. Jedes Bearbeitungswerkzeug hat eine eigene Farbe, der
  Tooltip nennt Funktion und Tastenkürzel.
- Seitenleiste und Werkzeugleiste lassen sich verschieben, abdocken oder ausblenden
- Helles und dunkles Design, Vollbild mit `F11`, deutsche Standarddialoge

Geplant: Seitenfunktionen, Zusammenfügen, Formulare und Stempel.

## Framework

- **PySide6** für die Oberfläche
- **PyMuPDF** (1.x) für Darstellung und Bearbeitung der PDFs. Die Version 2.x wird bewusst
  nicht verwendet, weil sie KI-Abhängigkeiten wie ONNX Runtime mitbringt.

## Projektstruktur

```text
TippExPdf/
├── src/
│   ├── __init__.py
│   ├── main.py
│   ├── build.py
│   ├── tools.py
│   ├── core/              # PDF-Logik ohne GUI-Abhängigkeit
│   │   ├── alignment.py   # Hilfslinien beim Verschieben
│   │   ├── geometry.py
│   │   └── pdf_document.py
│   └── ui/                # Qt-Oberfläche
│       ├── icons.py       # Symbole für Menüs und Werkzeugleiste
│       ├── main_window.py
│       ├── page_view.py
│       ├── render_worker.py
│       └── themes.py
├── tests/
├── LICENSE
├── pyproject.toml
└── README.md
```

## Lizenz

TippExPdf steht unter der [GNU Affero General Public License v3.0](LICENSE).
Grund dafür ist die verwendete Bibliothek PyMuPDF, die ebenfalls unter der AGPL steht.
