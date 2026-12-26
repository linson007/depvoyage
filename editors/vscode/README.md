# DepVoyage for Visual Studio Code

Run a private CLI review from a trusted local VS Code workspace. This development extension requires VS Code 1.85 or later, Git and an installed DepVoyage CLI.

1. Run `depvoyage init` from the project root and finish indexing.
2. From the DepVoyage source checkout, open the indexed folder in the extension development host.

   ```sh
   code --extensionDevelopmentPath="$PWD/editors/vscode" /path/to/indexed-folder
   ```

3. If the CLI is outside the editor's PATH, set `depvoyage.executable` to its absolute path in user settings.
4. Save a file and run **DepVoyage: Review Active File**, or run **DepVoyage: Review Staged Changes** from the Command Palette. For staged changes in a multi-root window, choose a registered workspace.
5. Inspect the **DepVoyage** output channel. Check the selected files, warnings, owners and tests before sharing any output.

The commands use `review --mode compare --explain` with the local folder as the saved workspace. They read saved files or the Git staging area. They do not refresh the index, run tests or post results. Refresh separately when other files change. Output is private and limited to 8 MiB and two minutes. Use the CLI for larger reviews. Remote and virtual folders are unsupported. This source extension has no Marketplace release.

From the checkout, run `node --test editors/vscode/extension.test.js` to check argument handling.
