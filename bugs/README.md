# Bug catalogue

`manifest.json` is the answer key for the evaluation (Phase 6).
Patches are generated from the playground-app repo with:

    git diff main..bug/NN-name --output=bugs/patches/NN-name.patch

Do not use `git diff > file` in Windows PowerShell (it writes UTF-16).
