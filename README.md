# Agent Filelight

A local, Filelight-style map for coding-agent workspaces. Scan a Git repo alongside folders where Codex, Claude, or T3 Code save artifacts. The scan opens as a standalone HTML report you can explore offline.

## Demo

[![32-second demo of the scan command and radial map](docs/demo-preview.gif)](docs/demo.mp4)

[Watch the full-resolution MP4](docs/demo.mp4) · [Download the MP4](https://github.com/pndh/agent-filelight/raw/refs/heads/main/docs/demo.mp4)

## Run it

Requires Python 3.10+ and Git. The scanner uses Python's standard library.

```bash
git clone https://github.com/pndh/agent-filelight.git
cd agent-filelight
python3 workspace_explorer/organize.py --repo /path/to/your/repo --html organizer.html
```

Open `organizer.html` in your browser. Click a folder ring to zoom in, or select a file to see where it came from and what references it. Switch between file count and bytes to change slice widths.

This command includes an artifact folder outside the repo and selected Git-ignored outputs inside it.

```bash
python3 workspace_explorer/organize.py --repo /path/to/your/repo \
  --agent-root "T3 Code=/path/to/agent-output" \
  --ignored-under eval_out \
  --html organizer-with-artifacts.html
```

Repeat `--agent-root` with a `Codex`, `Claude`, or `T3 Code` label. `--ignored-under` takes a directory relative to the scanned repo. Use `--no-history` to skip workspace-matched local agent history, or `--json organizer.json` to save the inventory as data.

## What the map shows

- **Markdown** includes project notes, instructions, and handoffs.
- **Agent artifacts** includes supported files from selected folders outside Git. The detail panel shows document references and agent events when available.
- **Review** flags unlinked byte-identical copies and unlinked files beyond the age threshold. Check the evidence before removing anything.
- **Broken links** shows missing local paths referenced in scanned Markdown.

The scan is read-only and uses file metadata, hashes, links, and supported local agent events. Generated reports can contain local paths.

Built from a workspace explorer generated with Qualia. The demo uses the public [rundoc](https://github.com/pndh/rundoc) repo and a small set of sample outputs.
