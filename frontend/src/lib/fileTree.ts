import type { WorkspaceFile } from "../types";

export interface FileTreeDir {
  kind: "dir";
  name: string;
  path: string;
  children: FileTreeEntry[];
}

export interface FileTreeFile {
  kind: "file";
  name: string;
  path: string;
  size: number;
}

export type FileTreeEntry = FileTreeDir | FileTreeFile;

export interface FileTreeRow {
  kind: "dir" | "file";
  name: string;
  path: string;
  size: number;
  depth: number;
  expanded: boolean;
}

const collator = new Intl.Collator(undefined, {
  numeric: true,
  sensitivity: "base",
});

function compareEntries(a: FileTreeEntry, b: FileTreeEntry): number {
  if (a.kind !== b.kind) return a.kind === "dir" ? -1 : 1;
  return collator.compare(a.name, b.name);
}

function sortTree(dir: FileTreeDir): void {
  dir.children.sort(compareEntries);
  for (const child of dir.children) {
    if (child.kind === "dir") sortTree(child);
  }
}

export function buildFileTree(files: readonly WorkspaceFile[]): FileTreeDir {
  const root: FileTreeDir = { kind: "dir", name: "", path: "", children: [] };
  const dirs = new Map<string, FileTreeDir>([["", root]]);

  for (const file of files) {
    const segments = file.path.split("/").filter(Boolean);
    if (segments.length === 0) continue;

    let parent = root;
    for (let i = 0; i < segments.length - 1; i += 1) {
      const path = segments.slice(0, i + 1).join("/");
      let dir = dirs.get(path);
      if (!dir) {
        dir = { kind: "dir", name: segments[i], path, children: [] };
        dirs.set(path, dir);
        parent.children.push(dir);
      }
      parent = dir;
    }

    parent.children.push({
      kind: "file",
      name: segments[segments.length - 1],
      path: file.path,
      size: file.size,
    });
  }

  sortTree(root);
  return root;
}

export function fileTreeRows(
  root: FileTreeDir,
  expanded: ReadonlySet<string>,
  query = ""
): FileTreeRow[] {
  const needle = query.trim().toLowerCase();
  if (needle) return filteredRows(root, needle);

  const rows: FileTreeRow[] = [];

  const walk = (dir: FileTreeDir, depth: number): void => {
    for (const entry of dir.children) {
      if (entry.kind === "file") {
        rows.push({
          kind: "file",
          name: entry.name,
          path: entry.path,
          size: entry.size,
          depth,
          expanded: false,
        });
        continue;
      }
      const open = expanded.has(entry.path);
      rows.push({
        kind: "dir",
        name: entry.name,
        path: entry.path,
        size: 0,
        depth,
        expanded: open,
      });
      if (open) walk(entry, depth + 1);
    }
  };

  walk(root, 0);
  return rows;
}

function filteredRows(root: FileTreeDir, needle: string): FileTreeRow[] {
  const matches = (entry: FileTreeEntry): boolean =>
    entry.kind === "file"
      ? entry.path.toLowerCase().includes(needle)
      : entry.children.some(matches);

  const rows: FileTreeRow[] = [];

  const walk = (dir: FileTreeDir, depth: number): void => {
    for (const entry of dir.children) {
      if (!matches(entry)) continue;
      if (entry.kind === "file") {
        rows.push({
          kind: "file",
          name: entry.name,
          path: entry.path,
          size: entry.size,
          depth,
          expanded: false,
        });
        continue;
      }
      rows.push({
        kind: "dir",
        name: entry.name,
        path: entry.path,
        size: 0,
        depth,
        expanded: true,
      });
      walk(entry, depth + 1);
    }
  };

  walk(root, 0);
  return rows;
}

export function ancestorPaths(path: string): string[] {
  const segments = path.split("/").filter(Boolean);
  const ancestors: string[] = [];
  for (let i = 0; i < segments.length - 1; i += 1) {
    ancestors.push(segments.slice(0, i + 1).join("/"));
  }
  return ancestors;
}

export function expandAncestors(
  expanded: ReadonlySet<string>,
  path: string
): ReadonlySet<string> {
  const ancestors = ancestorPaths(path);
  if (ancestors.every((dir) => expanded.has(dir))) return expanded;
  const next = new Set(expanded);
  for (const dir of ancestors) next.add(dir);
  return next;
}

export function toggleDir(
  expanded: ReadonlySet<string>,
  path: string
): ReadonlySet<string> {
  const next = new Set(expanded);
  if (next.has(path)) next.delete(path);
  else next.add(path);
  return next;
}

export type TreeKey =
  | "ArrowUp"
  | "ArrowDown"
  | "ArrowLeft"
  | "ArrowRight"
  | "Home"
  | "End";

const TREE_KEYS: ReadonlySet<string> = new Set<TreeKey>([
  "ArrowUp",
  "ArrowDown",
  "ArrowLeft",
  "ArrowRight",
  "Home",
  "End",
]);

export function isTreeKey(key: string): key is TreeKey {
  return TREE_KEYS.has(key);
}

export interface TreeKeyAction {
  focusPath: string | null;
  toggle: string | null;
}

const STAY: TreeKeyAction = { focusPath: null, toggle: null };

export function treeKeyAction(
  rows: readonly FileTreeRow[],
  currentPath: string,
  key: TreeKey
): TreeKeyAction {
  const index = rows.findIndex((row) => row.path === currentPath);
  if (index < 0) return STAY;
  const row = rows[index];

  switch (key) {
    case "ArrowUp":
      return index > 0 ? { focusPath: rows[index - 1].path, toggle: null } : STAY;
    case "ArrowDown":
      return index < rows.length - 1
        ? { focusPath: rows[index + 1].path, toggle: null }
        : STAY;
    case "Home":
      return rows.length > 0 ? { focusPath: rows[0].path, toggle: null } : STAY;
    case "End":
      return rows.length > 0
        ? { focusPath: rows[rows.length - 1].path, toggle: null }
        : STAY;
    case "ArrowRight": {
      if (row.kind !== "dir") return STAY;
      if (!row.expanded) return { focusPath: null, toggle: row.path };
      const firstChild = rows[index + 1];
      return firstChild && firstChild.depth === row.depth + 1
        ? { focusPath: firstChild.path, toggle: null }
        : STAY;
    }
    case "ArrowLeft": {
      if (row.kind === "dir" && row.expanded) {
        return { focusPath: null, toggle: row.path };
      }
      for (let i = index - 1; i >= 0; i -= 1) {
        if (rows[i].depth < row.depth) {
          return { focusPath: rows[i].path, toggle: null };
        }
      }
      return STAY;
    }
  }
}
