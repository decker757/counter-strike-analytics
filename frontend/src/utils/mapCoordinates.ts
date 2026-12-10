/** Game-world rectangle that the map image covers. */
export interface MapBounds {
  minX: number;
  maxX: number;
  minY: number;
  maxY: number;
}

/** Where the map image is drawn: its game bounds plus its size and position in pixels. */
export interface MapView {
  bounds: MapBounds;
  width: number;
  height: number;
  offsetX: number;
  offsetY: number;
}

/**
 * Convert a game position to canvas pixels.
 * Game Y points up and canvas Y points down, so Y is flipped.
 */
export function gameToCanvas(
  gameX: number,
  gameY: number,
  view: MapView,
): { x: number; y: number } {
  const { bounds, width, height, offsetX, offsetY } = view;
  const fractionX = (gameX - bounds.minX) / (bounds.maxX - bounds.minX);
  const fractionY = (bounds.maxY - gameY) / (bounds.maxY - bounds.minY);
  return {
    x: fractionX * width + offsetX,
    y: fractionY * height + offsetY,
  };
}
