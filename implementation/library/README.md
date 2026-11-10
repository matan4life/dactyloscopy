# implementation/library/

Python modules that a run imports. The image sets `PYTHONPATH=/work`, so a module is reached by its path from the repository root. There is no packaging file.
A module that needs a command form gets a script in `scripts/` that imports and calls it.
Not here: source compiled into a binary, or code that shells out to one of this repository's own files.
