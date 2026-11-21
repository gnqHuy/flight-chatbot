import type { Element, ElementContent, Root, RootContent } from 'hast';

/**
 * Plugin rehype cho react-markdown: cột bảng mà MỌI ô (bỏ ô trống / "—") là số → căn phải (align="right", react-markdown
 * đổi thành style text-align) + class `tabular-nums whitespace-nowrap` (chữ số cùng bề rộng → hàng số thẳng cột).
 *
 * Vì sao không để LLM tự ghi căn lề bằng cú pháp GFM (`---:`): model gần như không bao giờ viết. Cột đã có căn lề
 * do markdown ghi → giữ nguyên.
 */

// đơn vị hay gặp sau số trong câu trả lời: tiền, cân nặng, kích thước, thời gian, số lượng
const UNIT = '(?:vnđ|vnd|đ|₫|usd|kg|g|cm|mm|km|m|h|giờ|phút|p|ngày|tuổi|kiện|chuyến|lượt|%)';
// 1 số kèm đơn vị: "1.590.000 VND", "12kg", "07:45", "2h"
const TOKEN = `\\d[\\d.,:]*\\s*${UNIT}?`;
// cả ô: "~1.590.000 VND", "56 x 36 x 23 cm", "2h 10m", "7 - 10 kg"
const NUMERIC_CELL = new RegExp(`^[~≈±+-]?\\s*${TOKEN}(?:\\s*[x×/–-]?\\s*${TOKEN})*\\.?$`, 'i');
// ô "không có giá trị" — không làm cột mất tính "số"
const EMPTY_CELL = /^(?:|-|—|–|n\/a)$/i;
const CELL_TAGS = new Set(['td', 'th']);
// tabular-nums: chữ số cùng bề rộng; nowrap: '1.590.000 VND' không bị ngắt dòng giữa số
const NUMERIC_CLASSES = ['tabular-nums', 'whitespace-nowrap'];

export default function rehypeNumericColumns() {
  return (tree: Root) => {
    visitElements(tree, (element) => {
      if (element.tagName === 'table') alignNumericColumns(element);
    });
  };
}

export function isNumericCell(text: string): boolean {
  return NUMERIC_CELL.test(text.trim());
}

function alignNumericColumns(table: Element): void {
  const headRows = rowsOf(childElement(table, 'thead'));
  const bodyRows = rowsOf(childElement(table, 'tbody'));
  const columnCount = Math.max(0, ...bodyRows.map((row) => cellsOf(row).length));
  for (let column = 0; column < columnCount; column++) {
    if (!isNumericColumn(bodyRows, column)) continue;
    for (const row of [...headRows, ...bodyRows]) {
      const cell = cellsOf(row)[column];
      if (cell) markRightAligned(cell);
    }
  }
}

function isNumericColumn(bodyRows: Element[], column: number): boolean {
  let numericCells = 0;
  for (const row of bodyRows) {
    const text = textOf(cellsOf(row)[column]).trim();
    if (EMPTY_CELL.test(text)) continue;
    if (!isNumericCell(text)) return false;
    numericCells++;
  }
  return numericCells > 0;
}

function markRightAligned(cell: Element): void {
  cell.properties = cell.properties || {};
  if (!cell.properties.align) cell.properties.align = 'right';     // căn lề markdown ghi sẵn → giữ
  const classes = Array.isArray(cell.properties.className) ? cell.properties.className : [];
  cell.properties.className = [...classes, ...NUMERIC_CLASSES];
}

// ── duyệt cây hast ────────────────────────────────────────────────────────────────────────────────────────────

function visitElements(node: Root | RootContent | ElementContent, visit: (element: Element) => void): void {
  if (node.type === 'element') visit(node);
  if ('children' in node) {
    for (const child of node.children) visitElements(child, visit);
  }
}

function childElement(parent: Element, tagName: string): Element | undefined {
  return parent.children.find((child): child is Element => child.type === 'element' && child.tagName === tagName);
}

function rowsOf(section: Element | undefined): Element[] {
  if (!section) return [];
  return section.children.filter((child): child is Element => child.type === 'element' && child.tagName === 'tr');
}

function cellsOf(row: Element): Element[] {
  return row.children.filter((child): child is Element => child.type === 'element' && CELL_TAGS.has(child.tagName));
}

function textOf(node: ElementContent | undefined): string {
  if (!node) return '';
  if (node.type === 'text') return node.value;
  if (node.type === 'element') return node.children.map(textOf).join('');
  return '';
}
