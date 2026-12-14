# Working on this site

## Pull request titles carry a version number

Every pull request title starts with `Update MAJOR.MINOR.PATCH · ` followed by a short description,
for example `Update 3.16.0 · Faster phones, lighter page, clearer hero and menu`.

- MAJOR: a full redesign or a change to how the site is built.
- MINOR: a new feature or section, or a visible design change.
- PATCH: fixes, content updates (talks, news, people in the tree) and automation fixes.

Take the number of the latest merged pull request titled this way and raise one part (MINOR or
MAJOR resets the parts after it to 0). Every pull request since #1 is numbered this way
(#1 is 1.0.0; #8 started 2.0.0 and #30 started 3.0.0).
