# disksprite
DiskSprite — A retro-futuristic Windows 11 drive manager for cleanup, NTFS program warping, drive optimization, and space-hog scanning.

## Moving and restoring folders on Windows

Use Python 3.12 or later. Close programs writing to either folder. DiskSprite checks the copied paths and file contents before switching. Robocopy copies data, attributes, timestamps and discretionary permissions. Owner and audit metadata are not copied. Junctions inside a tree and overlapping destinations are rejected.

The original folder remains as a rollback copy. Check the path shown after completion, compare any late changes and remove that backup yourself only after verification. Restoring also retains the former target. This requires room for both copies.

If interrupted, inspect warped_folders.pending.json next to the records file in the working directory. It lists the source, target and rollback path. Preserve all copies. If the source is missing during a forward move, rename the rollback folder back to its original name. For an interrupted restore, the target still holds the files and the temporary junction has the rollback name plus .junction. Reconcile the junction and warped_folders.json before archiving the pending file. Do not delete a folder through its junction.


## Look and icon

The default "Atomic Age" theme uses dusty 1950s colors on Windows and Android. The terminal themes are still in the theme menu.

`python make_icon.py` redraws the icon and exports every Windows and Android size. It needs Pillow and rsvg-convert.

Bundled fonts: Jost and Courier Prime (SIL Open Font License), Yellowtail (Apache License 2.0). The licenses are in `assets/fonts`.
