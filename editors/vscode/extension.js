"use strict";

const {execFile} = require("node:child_process");
const path = require("node:path");
const {promisify} = require("node:util");
const run = promisify(execFile);

function reviewArgs(root, file) {
  const args = ["review", "--workspace", root, "--mode", "compare", "--explain"];
  if (!file) return [...args, "--staged"];
  const relative = path.relative(root, file);
  if (!relative || relative === ".." || relative.startsWith(".." + path.sep) || path.isAbsolute(relative)) {
    throw new Error("Select a file in the indexed workspace.");
  }
  return [...args, "--file=" + relative.split(path.sep).join("/")];
}

function activate(context) {
  const vscode = require("vscode");
  const {workspace, window} = vscode;
  const channel = window.createOutputChannel("DepVoyage");
  context.subscriptions.push(channel);

  async function review(staged) {
    if (!workspace.isTrusted) return void window.showWarningMessage("Review requires a trusted workspace.");
    const doc = window.activeTextEditor?.document;
    if (!staged && (doc?.uri.scheme !== "file" || doc.isDirty)) {
      return void window.showWarningMessage("Open and save a local file before reviewing it.");
    }
    const folders = workspace.workspaceFolders || [];
    const folder = staged
      ? (folders.length === 1 ? folders[0] : await window.showWorkspaceFolderPick())
      : workspace.getWorkspaceFolder(doc.uri);
    if (!folder || folder.uri.scheme !== "file") {
      return void window.showWarningMessage("Select a local folder registered with DepVoyage.");
    }
    const executable = workspace.getConfiguration("depvoyage").get("executable", "depvoyage");
    if (executable !== "depvoyage" && !path.isAbsolute(executable)) {
      return void window.showErrorMessage("Set depvoyage.executable to an absolute path.");
    }
    try {
      const args = reviewArgs(folder.uri.fsPath, staged ? null : doc.uri.fsPath);
      const {stdout} = await run(executable, args, {
        cwd: folder.uri.fsPath, shell: false, windowsHide: true, timeout: 120000, maxBuffer: 8388608
      });
      channel.replace(stdout);
      channel.show(true);
    } catch {
      channel.clear();
      window.showErrorMessage("Review failed. Check the CLI path and run depvoyage review in the indexed folder for details.");
    }
  }

  for (const [command, staged] of [["reviewFile",false], ["reviewStaged",true]]) {
    context.subscriptions.push(vscode.commands.registerCommand("depvoyage." + command, () => review(staged)));
  }
}

module.exports = {activate, reviewArgs};
