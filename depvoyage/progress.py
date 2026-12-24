"""Terminal progress for the managed filesystem index."""

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from time import monotonic


@dataclass
class Repository:
    path: Path
    number: int
    started: float
    files: int = 0


class IndexProgress:
    def __init__(self, root):
        self.root = root
        self.expected = 0
        self.stack = []
        self.active = {}
        self.count = self.done = 0
        self.last = 0
        self.live = False
        self.terminal = sys.stdout.isatty() and os.environ.get("TERM") != "dumb"
        self.started = None

    def scanning(self, repo):
        self.expected += 1
        print(f"Scanning repository {repo if repo.parts else self.root.name}", flush=True)

    def begin_batch(self, counts):
        """Track interleaved worker results in checkout discovery order."""
        self.started = monotonic()
        for name, (_, total) in counts.items():
            self.count += 1
            repo = Repository(Path(name), self.count, self.started)
            self.active[name] = repo
            self.render("Indexing", repo)
            if not total:
                self.processed(name, 0, 0)

    def processed(self, name, done, total):
        repo = self.active[name]
        repo.files = done
        if done == total:
            self.done += 1
            self.render("Processed", self.active.pop(name))
        elif self.terminal and monotonic() - self.last >= 0.25:
            self.render("Indexing", repo, live=True)

    def directory(self, path, checkout):
        if self.started is None:
            self.started = monotonic()
        # os.walk is depth-first. Close a checkout when we leave its subtree.
        while self.stack and self.stack[-1].path not in path.parents:
            self.complete()
        if checkout:
            self.count += 1
            self.stack.append(Repository(path, self.count, monotonic()))
            self.render("Indexing", self.stack[-1])

    def file(self):
        if self.stack:
            self.stack[-1].files += 1
            if self.terminal and monotonic() - self.last >= 0.25:
                self.render("Indexing", self.stack[-1], live=True)

    def complete(self):
        self.done += 1
        self.render("Processed", self.stack.pop())

    def render(self, action, repo, live=False):
        self.last = monotonic()
        name = repo.path if repo.path.parts else self.root.name
        line = f"{action} repository {name}"
        if self.expected and self.count <= self.expected:
            line += f" [{repo.number}/{self.expected}]"
        if live or action == "Processed":
            unit = "file" if repo.files == 1 else "files"
            line += f" · {repo.files} {unit} · {self.last - repo.started:.1f}s"
            if self.expected and self.count <= self.expected:
                ratio = self.done / self.expected
                if self.terminal:
                    filled = int(12 * ratio)
                    line += f"  [{'#' * filled}{'-' * (12 - filled)}] {ratio:.0%}"
                else:
                    line += f" · {ratio:.0%} of repositories complete"
        if live:
            line = line[: shutil.get_terminal_size().columns - 1]
        if self.live:
            print("\r\033[K", end="")
        print(line, end="" if live else "\n", flush=True)
        self.live = live

    def finish(self):
        while self.stack:
            self.complete()
        if self.count:
            print(
                f"Repository pass finished in {monotonic() - self.started:.1f}s. Finalizing index…",
                flush=True,
            )
