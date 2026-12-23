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
- Seitenliste mit Vorschaubildern und Seitenvorschau mit Zoom (auch `Strg` + Mausrad)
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
  Standardschrift. Schrift, Größe und Farbe lassen sich im Dialog auch frei wählen. Der Rest
  der Zeile rückt passend nach. In rechtsbündigen Spalten, z. B. bei Beträgen, bleibt die rechte
  Kante stehen und der Text wächst nach links. Stößt er an den Nachbartext, weist die
  Statuszeile darauf hin.
- **Verschieben** (`Strg+4`): Text markieren und mit der Maus ziehen oder mit den Pfeiltasten
  verschieben (1 pt, mit Umschalt 10 pt). Die Zeichen werden unverändert mit ihrer
  Originalschrift verschoben. Pinke Hilfslinien zeigen, wenn die Grundlinie, die linke oder
  die rechte Kante mit anderem Text auf der Seite übereinstimmt. Der Bezugstext ist dabei pink
  umrandet. Beim Ziehen rastet der Text dort ein; mit gedrückter `Strg`-Taste lässt er sich frei
  verschieben. Text im sichtbaren Ausschnitt hat Vorrang. Passt dort nichts, zählt auch Text
  außerhalb; ein Schild am Rand nennt ihn dann. Fußnotenziffern sind keine Bezugspunkte.
- **Text einfügen** (`Strg+5`): Auf die Stelle klicken, an der die Grundlinie beginnt, und Text,
  Schrift, Größe und Farbe wählen. Mehrere Zeilen sind möglich.
- **Schwärzen** (`Strg+6`): Wort anklicken oder Bereich aufziehen, auch über Bilder. Bis zum
  Speichern lässt sich die Schwärzung rückgängig machen. Beim Speichern werden die Inhalte
  endgültig entfernt:
  - Jede Seite mit einer Schwärzung wird durch ein Bild (300 dpi) ersetzt, in dem die Stellen
    schwarz sind. Links, Kommentare und Formularfelder gibt es auf diesen Seiten nicht mehr.
  - Der übrige sichtbare Text dieser Seiten wird als unsichtbare Textebene neu geschrieben. Er
    lässt sich weiter markieren, kopieren und durchsuchen, aber nicht mehr sinnvoll ändern.
    Ist nur ein Teil eines Wortes geschwärzt, bleiben Anfang und Ende kopierbar: Aus
    „Herausforderung“ wird ohne „der“ beim Kopieren „Herausfor ung“.
  - Um von Hand nur einen Wortteil zu schwärzen, „Ausrichten“ ausschalten. Sonst wird die
    Markierung auf ganze Wörter erweitert.
  - **Zufällige Symbole statt Balken**: im Menü „Bearbeiten“ oder in der Suchleiste einschalten.
    Der Text wird dann durch Zeichen wie `#$%&` an derselben Stelle ersetzt. Sie werden
    unabhängig vom Text ausgelost und mitkopiert. Liegt an der Stelle nicht nur sichtbarer Text,
    z. B. ein Bild oder ein Scan, wird sie trotzdem mit einem Balken geschwärzt. Das gilt auch
    für Seiten, die schon einmal geschwärzt und gespeichert wurden.
  - Bei Scans mit Texterkennung wird deren Text auf geschwärzten Seiten weggelassen. Er kann
    verrutscht oder falsch erkannt sein und so Teile geschwärzter Wörter enthalten. Die
    Statuszeile nennt die betroffenen Seiten.
  - Aus dem ganzen Dokument verschwinden Metadaten, Lesezeichen, Sprungmarken, Anhänge,
    Skripte, Signaturen und Barrierefreiheits-Angaben, weil sie dieselben Daten enthalten
    können. Formularfelder auf anderen Seiten werden zu normalem Text.
  - Der Rückgängig-Verlauf wird geleert.
  - Nicht erfasst werden der Dateiname, die unveränderte Originaldatei und weitere Stellen, an
    denen dieselbe Angabe steht, z. B. auf anderen Seiten oder in Kommentaren dort. Die Länge
    eines Balkens oder der Symbole kann Rückschlüsse auf kurze Wörter zulassen. Ebenso der Rest
    eines Wortes, von dem nur ein Teil geschwärzt ist.
- Links bleiben erhalten und wandern mit, wenn ihr Text geändert oder verschoben wird.
- **Suchen und ersetzen** (`Strg+F`, weiter mit `F3`): alle Seiten durchsuchen, Treffer einzeln
  oder alle auf einmal ersetzen. Begriffe, die auf zwei Zeilen umbrochen sind, werden nicht
  gefunden. Senkrechter Text wird gefunden, aber nicht ersetzt. Treffer lassen sich dort auch
  einzeln oder alle auf einmal schwärzen, wahlweise mit zufälligen Symbolen.
- **Seiten** drehen, löschen und verschieben, auch mehrere auf einmal: in der Seitenleiste
  auswählen (`Strg` oder `Umschalt` für mehrere) und das Menü „Seiten“, die rechte Maustaste oder
  Ziehen mit der Maus verwenden.
- **PDF einfügen** (`Strg+Umschalt+I`): Alle Seiten einer oder mehrerer Dateien nach der aktuellen
  Seite einfügen. Lesezeichen der eingefügten Dateien werden nicht übernommen.
- Markieren per Mausziehen oder Klick auf ein Wort. „Am Text ausrichten“ passt die Markierung
  an die berührten Wörter an.
- Rückgängig (`Strg+Z`) und Wiederholen (`Strg+Y`), Nachfrage bei ungespeicherten Änderungen.
  Möglich sind bis zu 30 Schritte. Bei großen Dateien sind es weniger, mindestens aber 3, damit
  der Arbeitsspeicher reicht (Obergrenze 512 MB).
- Symbole in Menüs und Werkzeugleiste. Jedes Bearbeitungswerkzeug hat eine eigene Farbe, der
  Tooltip nennt Funktion und Tastenkürzel.
- Seitenleiste und Werkzeugleiste lassen sich verschieben, abdocken oder ausblenden
- Helles und dunkles Design, Vollbild mit `F11`, deutsche Standarddialoge

Geplant: Formulare und Stempel.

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
│   │   ├── columns.py     # Rechtsbündige Spalten erkennen
│   │   ├── font_reuse.py  # Eingebettete Schriften weiterverwenden
│   │   ├── fonts.py       # Schriftauswahl
│   │   ├── geometry.py
│   │   ├── links.py       # Links beim Bearbeiten erhalten
│   │   ├── pdf_document.py
│   │   ├── redaction.py   # Inhalte sicher schwärzen
│   │   ├── symbols.py     # Zufällige Symbole statt Balken
│   │   ├── text_layer.py  # Kopierbarer Text für geschwärzte Seiten
│   │   ├── text_runs.py   # Text einer Seite lesen und durchsuchen
│   │   └── text_stamp.py  # Text unverändert versetzen
│   └── ui/                # Qt-Oberfläche
│       ├── icons.py       # Symbole für Menüs und Werkzeugleiste
│       ├── main_window.py
│       ├── page_list.py   # Seitenleiste
│       ├── page_view.py
│       ├── render_worker.py
│       ├── search_bar.py
│       ├── text_dialog.py # Text ändern und einfügen
│       └── themes.py
├── tests/
├── LICENSE
├── pyproject.toml
└── README.md
```

## Lizenz

TippExPdf steht unter der [GNU Affero General Public License v3.0](LICENSE).
Grund dafür ist die verwendete Bibliothek PyMuPDF, die ebenfalls unter der AGPL steht.
