/**
 * Tooltip Positioning Utilities
 *
 * Provides consistent tooltip positioning logic across visualization components.
 * Handles viewport edge detection to prevent tooltip overflow.
 *
 * @module utils/tooltip
 */

/**
 * Default tooltip dimensions for overflow calculations.
 */
const DEFAULT_TOOLTIP_WIDTH = 300;
const DEFAULT_TOOLTIP_HEIGHT = 200;
const DEFAULT_OFFSET = 15;
const MIN_EDGE_PADDING = 10;

/**
 * Calculate optimal tooltip position that avoids viewport edges.
 *
 * @param {MouseEvent} event - Mouse event with clientX and clientY
 * @param {Object} options - Optional configuration
 * @param {number} options.tooltipWidth - Approximate tooltip width (default: 300)
 * @param {number} options.tooltipHeight - Approximate tooltip height (default: 200)
 * @param {number} options.offset - Distance from cursor (default: 15)
 * @returns {Object} Position object with x and y coordinates
 *
 * @example
 * const pos = calculateTooltipPosition(event);
 * // Returns: { x: 150, y: 200 }
 *
 * const pos = calculateTooltipPosition(event, { tooltipWidth: 400 });
 * // Returns position accounting for 400px wide tooltip
 */
export function calculateTooltipPosition(event, options = {}) {
  const {
    tooltipWidth = DEFAULT_TOOLTIP_WIDTH,
    tooltipHeight = DEFAULT_TOOLTIP_HEIGHT,
    offset = DEFAULT_OFFSET,
  } = options;

  const viewportWidth = window.innerWidth;
  const viewportHeight = window.innerHeight;

  // Default: position to the right and below cursor
  let x = event.clientX + offset;
  let y = event.clientY + offset;

  // If tooltip would overflow right edge, position to the left of cursor
  if (x + tooltipWidth > viewportWidth) {
    x = event.clientX - tooltipWidth - offset;
  }

  // If tooltip would overflow bottom edge, position above cursor
  if (y + tooltipHeight > viewportHeight) {
    y = event.clientY - tooltipHeight - offset;
  }

  // Ensure minimum padding from edges
  x = Math.max(MIN_EDGE_PADDING, x);
  y = Math.max(MIN_EDGE_PADDING, y);

  return { x, y };
}

/**
 * Mark a tooltip part as bold.
 * @param {string|number} text - Text to show
 * @returns {{tag: string, text: string|number}} Part for {@link renderLines}
 */
export const strong = (text) => ({ tag: 'strong', text });

/**
 * Mark a tooltip part as emphasised.
 * @param {string|number} text - Text to show
 * @returns {{tag: string, text: string|number}} Part for {@link renderLines}
 */
export const em = (text) => ({ tag: 'em', text });

/**
 * Replace an element's content with lines of text. Everything goes in as text
 * nodes, so labels and identifiers from the database are never parsed as HTML.
 * Use this instead of d3's `.html()`.
 *
 * @param {Element} element - Tooltip or legend element
 * @param {Array<Array<string|number|{tag: string, text: string|number}>>} lines -
 *   Lines, each a list of parts: plain text, or `strong()` / `em()` parts
 *
 * @example
 * renderLines(tooltip.node(), [[strong(label)], ['Count: ', strong(12)]]);
 */
export function renderLines(element, lines) {
  element.replaceChildren();
  lines.forEach((parts, index) => {
    if (index > 0) element.append(document.createElement('br'));
    parts.forEach((part) => {
      if (part === null || typeof part !== 'object') {
        element.append(String(part));
        return;
      }
      const node = document.createElement(part.tag);
      node.textContent = String(part.text);
      element.append(node);
    });
  });
}
