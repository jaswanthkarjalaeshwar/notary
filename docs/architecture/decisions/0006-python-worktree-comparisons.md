# 6. Working-tree comparisons are computed in Python

Status: accepted

The independent review showed that a repository filter driver still ran during static analysis when its name used upper-case letters or when `core.attributesFile` referenced it: deciding when git applies a filter means re-implementing its attribute lookup.

Decision: no git command that notary runs reads working-tree content. The base side comes from `git ls-tree` or `git ls-files -s`, raw blobs from `git cat-file --batch` (no `--filters` or `--textconv`), working-tree files are hashed and read through the path guard, and untracked files come from `git ls-files --others --exclude-standard`. A file is changed when its blob id differs and its content still differs after CRLF normalization. Skip-worktree entries are not compared, as in git. The approach follows the one taken by the shockwave project.

Consequences: filter drivers cannot run in any mode, so `--trust-repo-config` was removed. Files that use a filter (for example LFS pointers) are compared as stored bytes. File mode changes are not detected.
