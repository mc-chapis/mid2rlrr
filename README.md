# mid2rlrr

MIDI to [Paradiddle](https://paradiddleapp.com/) chart format converter

<img width="694" height="386" alt="preview" src="https://github.com/user-attachments/assets/d18d2cac-f0c2-407c-869d-788d84223913" />


This tool is meant for DAW users, allowing them to quickly generate song folders and update existing charts, using the workflow they're already used to as the basis for charting.

- This tool **does not** convert charts from five-fret rhythm games. For that, please use [ParadiddleUtilities](https://github.com/emretanirgan/ParadiddleUtilities);
- This tool **is not** a general chart editing software. For that purpose, please use [ParEdit](https://github.com/CANA-Dan/ParEdit).

**DISCLAIMER**: this tool was created by CODEXing all over the place (i.e. vibecoding); if that makes you uncomfortable, you're free to utilize one of the above alternatives instead.

## Instructions

Before using the tool, you need these files in advance:
- Song audio file(s);
- MIDI file with the drum transcription;
- A drumkit .rlrr created in Paradiddle itself;
- (optional) Album art;
- (optional) Preview audio file (mid2rlrr can also generate this).

### Creating a new song
- Fill the song-related data in the Metadata tab (including loading the album art, if there's one);
- Load the audio file(s) in the Audio tab;
  - A preview audio can be auto-generated via the "Timestamp" option - just select the starting point, and it'll generate a 30 second preview file with fadein/fadeout;
- Import the drumkit created in Paradiddle in the Drumkit tab, by pressing the "Import Drumkit" button;
- Adjust the MIDI IDs for each drum piece so they match the MIDI file you'll be supplying (press the ▶ button to expand the list item and show its extra fields);
- Load the MIDI file in the MIDI tab, and select the correct drum track if it doesn't happen automatically.
- Take the chance to verify the note counts. If the threshold for ghosts/accents is wrong, the note counts for those will be wrong; if the MIDI mapping in the Drumkit tab is wrong, there'll likely be ignored notes (not matching any drum piece);
- Use the Chart Preview tab to verify that, indeed, the MIDI notes are going to their correct lanes. If you're unhappy about the drum lane ordering, just reorder them in the Drumkit tab (by pressing the ▲ and ▼ to the right of the list item);
- Once everything's good, click "Export folder", and it'll create an appropriately named folder in the place you choose (`Documents/Paradiddle/Songs/` is recommended, so the folder is already created in your custom songs folder);
  - If you already have created the folder beforehand, use "Export .rlrr" instead.

### Updating an existing song
- Use File > Load and select the .rlrr you want to update;
- Make the desired edits, and click Update .rlrr;
  - If you edit metadata/audio/drumkit, but don't load a MIDI, the update will retain the existing note data in the .rlrr file;
  - If you _do_ load a MIDI, the note data will be replaced with the MIDI one.

This is useful for quick metadata or chart edits, without having to recreate the entire song package.

### Export .mid from .rlrr

This tool also converts the other way around - useful if you lost the source project for a given chart.

- Use File > Load and select the .rlrr you want to convert;
- Check the MIDI IDs in the Drumkit tab - for the most part, the first binding will be used, except for the hihat, which will use the first binding for closed, and try to use the second for open (if this information exists in the chart);
- Click File > Export MIDI to save the .mid file in your desired location.

## Requirements

On Windows, just download the .7z file in [Releases](https://github.com/mc-chapis/mid2rlrr/releases/latest) and run `mid2rlrr.exe`.

On Linux, you'll need `ffmpeg` and `python`/`python3` (Python 3.10+) installed, as well as the packages listed in `requirements.txt` (which can be installed via `pip install -r requirements.txt`). Then, run `python main.py` (or `python3 main.py` in some environments) to execute the program.

If you've made changes to the source code and want to generate a Windows package, just run `./build.ps1` in a Windows PowerShell terminal.
