# DepVoyage for Visual Studio Code

Run a private CLI review from a trusted local VS Code workspace. This development extension requires VS Code 1.85 or later, Git and an installed DepVoyage CLI.

## Run a review in VS Code

1. [Install DepVoyage](../../README.md#install-it-yourself). Run `depvoyage init --client none` at the project root and verify the result with `depvoyage doctor`. Use the exact indexed folder in VS Code. The commands work without an MCP client.
2. From the DepVoyage source checkout, open the indexed folder in the extension development host.

   ```sh
   code --extensionDevelopmentPath="$PWD/editors/vscode" /path/to/indexed-folder
   ```

3. If the CLI is outside the editor's PATH, set `depvoyage.executable` to its absolute path in user settings.
4. Save a file and run **DepVoyage: Review Active File**, or run **DepVoyage: Review Staged Changes** from the Command Palette. For staged changes in a multi-root window, choose a registered workspace.
5. Inspect the **DepVoyage** output channel. Check the selected files, warnings, owners and tests before sharing any output.

## Check the same change in the terminal

From the indexed Git root, replace `src/pricing.py` with a saved path. The first command selects one working file and the second selects the staged changes.

```sh
depvoyage review --workspace "$PWD" --mode compare --explain --file=src/pricing.py
depvoyage review --workspace "$PWD" --mode compare --explain --staged
```

Both commands use [Git comparison](../../architecture/SMALL_TEAM.md#review-git-edits) with the local folder as the saved workspace. They read saved files or the Git staging area. They do not refresh the index, run tests or post results. Refresh separately when other files change. Output is private and limited to 8 MiB and two minutes. Use the CLI for larger reviews. Remote and virtual folders are unsupported. This source extension has no Marketplace release.

The private dashboard’s **Open in VS Code** and **Open in Cursor** links use installed URL handlers independently of this extension. Verify the path before opening a file.

From the checkout, run `node --test editors/vscode/extension.test.js` to check argument handling.
