export type DrawerSide = "left" | "right";

export interface DrawerViewInput {
  leftNarrow: boolean;
  rightNarrow: boolean;
  open: DrawerSide | null;
  traceOpen: boolean;
}

export interface DrawerView {
  overlayVisible: boolean;
  backgroundInert: boolean;
  closeOnWiden: boolean;
  closeForTrace: boolean;
  justify: DrawerSide | null;
}

export function drawerView({
  leftNarrow,
  rightNarrow,
  open,
  traceOpen,
}: DrawerViewInput): DrawerView {
  const openNarrow =
    open === "left" ? leftNarrow : open === "right" ? rightNarrow : false;
  const closeOnWiden = open !== null && !openNarrow;
  const closeForTrace = traceOpen && open !== null;
  const justify = openNarrow && !traceOpen ? open : null;
  const overlayVisible = justify !== null;

  return {
    overlayVisible,
    backgroundInert: overlayVisible,
    closeOnWiden,
    closeForTrace,
    justify,
  };
}
