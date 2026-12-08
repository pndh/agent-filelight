# Agent Filelight

A local, Filelight-style map for coding-agent workspaces. Scan a Git repo alongside folders where Codex, Claude, or T3 Code save artifacts. The scan opens as a standalone HTML report you can explore offline.

## Demo

[![32-second demo of the scan command and radial map](docs/demo-preview.gif)](docs/demo.mp4)

[Watch the full-resolution MP4](docs/demo.mp4) · [Download the MP4](https://github.com/pndh/agent-filelight/raw/refs/heads/main/docs/demo.mp4)

## Usage

You'll need Python 3.10 or newer and Git.

```bash
git clone https://github.com/pndh/agent-filelight.git
cd agent-filelight
python3 workspace_explorer/organize.py --repo /path/to/your/repo --html organizer.html
```

Open `organizer.html` in your browser. Click a folder to zoom in or a file to see its details. You can size the slices by file count or bytes.

If your agent saved files outside the repo, add that folder with `--agent-root`. Use `--ignored-under` to pick up ignored files in a repo folder like `eval_out`.

```bash
python3 workspace_explorer/organize.py --repo /path/to/your/repo \
  --agent-root "T3 Code=/path/to/agent-output" \
  --ignored-under eval_out \
  --html organizer-with-artifacts.html
```

You can pass `--agent-root` more than once with labels like `Codex`, `Claude`, or `T3 Code`. Add `--no-history` to skip local agent history or `--json organizer.json` to save a JSON copy.

## Features

- Find README files, notes, and agent handoffs.
- See artifacts saved outside the repo and jump to the files that reference them when available.
- Spot exact duplicates and older files that have no references in the scan.
- Find broken links to local files in Markdown.

The scan is read-only. Reports can contain local paths.

Built from a workspace explorer generated with Qualia. The demo uses the public [rundoc](https://github.com/pndh/rundoc) repo and a small set of sample outputs.
