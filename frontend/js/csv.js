// CSV that Excel opens correctly with Vietnamese text.

/** Excel splits on ";" in locales that write decimals with a comma (for example vi-VN). */
export const defaultSeparator = () => ((1.5).toLocaleString().includes(',') ? ';' : ',');

function cell(value, separator) {
  let text;
  if (typeof value === 'number') {
    text = separator === ';' ? String(value).replace('.', ',') : String(value);
  } else {
    text = String(value ?? '');
    // Output of uploaded code must never be evaluated as a spreadsheet formula.
    if (/^[=+\-@\t\r]/.test(text) && !/^[+-]?\d+([.,]\d+)?$/.test(text)) text = `'${text}`;
  }
  return `"${text.replace(/"/g, '""')}"`;
}

/** UTF-8 byte order mark first, so Excel does not guess a legacy code page. */
export const toCsv = (rows, separator = ',') =>
  `﻿${rows.map((row) => row.map((value) => cell(value, separator)).join(separator)).join('\r\n')}\r\n`;
