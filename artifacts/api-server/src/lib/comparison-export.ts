import ExcelJS from "exceljs";
import type { ComparisonSheet, ComparisonSheetRow, SheetValues } from "@workspace/api-zod";

/** Text stays text: do not allow exported names/rules to become spreadsheet code. */
export function safeDelimited(value: unknown): string {
  const text = String(value ?? "").replace(/\r?\n|\r|\t/g, " ");
  return typeof value === "string" && /^[\s]*[=+\-@]/.test(text) ? "'" + text : text;
}

export function comparisonCsv(data: ComparisonSheet): string {
  const quote = (v: unknown) => `"${safeDelimited(v).replace(/"/g, '""')}"`;
  return "\uFEFF" + [
    data.columns.map(c => quote(c.label)).join(","),
    ...data.rows.map(row => data.columns.map(col => {
      const value = row.values[col.key];
      return quote(col.format === "percent" && typeof value === "number" ? (value * 100).toFixed(2) + "%" : value);
    }).join(",")),
  ].join("\r\n") + "\r\n";
}

const currency = '"$"#,##0.00;[Red]-"$"#,##0.00';
const formats: Record<string, string> = {
  currency, percent: "0.00%;[Red]-0.00%", number: "0.##", decimal: "0.0000",
};
const fills = ["153C48", "285766", "376D67", "6D4D2F"];
const cellValue = (value: unknown): string | number => value == null ? "" : typeof value === "number" ? value : String(value);

function columnLetter(index: number): string {
  let n = index + 1, result = "";
  while (n) { n--; result = String.fromCharCode(65 + n % 26) + result; n = Math.floor(n / 26); }
  return result;
}

function formulas(row: ComparisonSheetRow, ref: (key: string) => string): Record<string, string> {
  if (row.kind === "market") return {};
  const r = ref;
  const result: Record<string, string> = {
    totalOutlay: `SUM(${r("leg_a_stake")},${r("leg_b_stake")},${r("contractCost")},${r("fee")})`,
    netA: `INT(ROUND((${r("leg_a_stake")}*${r("leg_a_decimal")}-${r("totalOutlay")})*100,8))/100`,
    netB: row.kind === "kalshi"
      ? `INT(ROUND((${r("contracts")}-${r("totalOutlay")})*100,8))/100`
      : `INT(ROUND((${r("leg_b_stake")}*${r("leg_b_decimal")}-${r("totalOutlay")})*100,8))/100`,
    minNet: `MIN(${r("netA")},${r("netB")})`,
    roi: `IF(${r("totalOutlay")}>0,${r("minNet")}/${r("totalOutlay")},0)`,
  };
  // Exchange costs and fees are immutable saved evidence. Applying a nonlinear
  // fee formula at VWAP is wrong; contract edits require the server ladder engine.
  for (const key of Object.keys(row.values)) {
    if (key.endsWith("_stake") && !key.startsWith("leg_") && row.values[key] != null) {
      result[key] = r(row.values.leg_a_book === key.split("_")[0] ? "leg_a_stake" : "leg_b_stake");
    }
  }
  return result;
}

function auditSheet(workbook: ExcelJS.Workbook, name: string, records: SheetValues[], note: string) {
  const sheet = workbook.addWorksheet(name);
  const keys = records.length ? Object.keys(records[0]) : ["status"];
  sheet.addRow([note]);
  sheet.mergeCells(1, 1, 1, Math.max(keys.length, 2));
  sheet.getRow(1).height = 56;
  sheet.getCell("A1").alignment = { wrapText: true, vertical: "top" };
  sheet.addRow(keys);
  sheet.getRow(2).font = { bold: true, color: { argb: "FFFFFFFF" } };
  sheet.getRow(2).fill = { type: "pattern", pattern: "solid", fgColor: { argb: "FF153C48" } };
  for (const record of records) sheet.addRow(keys.map(k => cellValue(record[k])));
  if (!records.length) sheet.addRow(["No saved records for this selection."]);
  sheet.views = [{ state: "frozen", xSplit: 1, ySplit: 2 }];
  sheet.columns.forEach(col => { col.width = 23; });
  sheet.autoFilter = { from: { row: 2, column: 1 }, to: { row: Math.max(3, sheet.rowCount), column: keys.length } };
}

export async function comparisonWorkbook(data: ComparisonSheet): Promise<Buffer> {
  const workbook = new ExcelJS.Workbook();
  workbook.creator = "Parlay NJ Arb Scanner (Observation Only)";
  workbook.created = new Date(data.generatedAt);
  workbook.calcProperties = { fullCalcOnLoad: true };
  const sheet = workbook.addWorksheet("Match_Comparison");
  const last = data.columns.length;
  sheet.addRow([data.notes + " Yellow cash-arb stake cells are editable what-if inputs only. Kalshi rows are locked historical evidence: use Hedges or Sheet View to recalculate contracts/stakes against saved ladders."]);
  sheet.mergeCells(1, 1, 1, last);
  sheet.getRow(1).height = 60;
  sheet.getCell("A1").alignment = { wrapText: true, vertical: "top" };
  sheet.getCell("A1").font = { color: { argb: "FF8C3A17" }, size: 10 };
  sheet.addRow(data.columns.map(c => c.group));
  sheet.addRow(data.columns.map(c => c.label));
  const indices = Object.fromEntries(data.columns.map((c, i) => [c.key, i]));
  let groupStart = 1, groupIndex = 0;
  for (let i = 1; i <= last; i++) {
    if (i < last && data.columns[i].group === data.columns[i - 1].group) continue;
    if (i > groupStart) sheet.mergeCells(2, groupStart, 2, i);
    for (let col = groupStart; col <= i; col++) {
      sheet.getCell(2, col).fill = { type: "pattern", pattern: "solid", fgColor: { argb: "FF" + fills[groupIndex % fills.length] } };
      sheet.getCell(2, col).font = { bold: true, color: { argb: "FFFFFFFF" } };
    }
    groupIndex++; groupStart = i + 1;
  }
  sheet.getRow(3).height = 48;
  sheet.getRow(3).font = { bold: true, size: 10 };
  sheet.getRow(3).alignment = { wrapText: true, vertical: "middle" };
  for (let i = 0; i < data.rows.length; i++) {
    const row = data.rows[i], n = i + 4;
    const ref = (key: string) => columnLetter(indices[key]) + n;
    const f = formulas(row, ref);
    sheet.addRow(data.columns.map(c => cellValue(row.values[c.key])));
    for (let j = 0; j < data.columns.length; j++) {
      const col = data.columns[j], cell = sheet.getCell(n, j + 1);
      cell.font = { name: col.format === "text" ? "Aptos" : "Consolas", size: 10 };
      cell.border = { bottom: { style: "hair", color: { argb: "FFD4DCDD" } }, right: { style: "hair", color: { argb: "FFD4DCDD" } } };
      cell.alignment = { vertical: "top", wrapText: col.format === "text" };
      if (formats[col.format]) cell.numFmt = formats[col.format];
      if (f[col.key]) cell.value = { formula: f[col.key], result: Number(row.values[col.key] ?? 0) };
      const editable = row.kind === "book_arb" && col.editable && col.key !== "contracts";
      cell.protection = { locked: !editable };
      if (editable) {
        cell.fill = { type: "pattern", pattern: "solid", fgColor: { argb: "FFFFF2CC" } };
        const isCount = col.key === "contracts";
        cell.dataValidation = {
          type: "custom", allowBlank: false, showErrorMessage: true, errorStyle: "stop",
          formulae: [isCount
            ? `AND(ISNUMBER(${ref(col.key)}),${ref(col.key)}>=0,${ref(col.key)}=INT(${ref(col.key)}),${ref(col.key)}<=${ref("depth")})`
            : `AND(ISNUMBER(${ref(col.key)}),${ref(col.key)}>=0,${ref(col.key)}=ROUND(${ref(col.key)},2))`],
          errorTitle: "Invalid what-if input",
          error: isCount ? "Use whole contracts within saved depth." : "Use a nonnegative stake with at most two decimals.",
        };
      }
      if (["freshness", "badges", "settlement"].includes(col.key)) {
        cell.note = "HISTORICAL / REVIEW REQUIRED. Settlement-conditional estimates only. Never a live execution instruction.";
      }
    }
  }
  await sheet.protect("", { selectLockedCells: true, selectUnlockedCells: true, autoFilter: true, sort: true });
  sheet.views = [{ state: "frozen", xSplit: 1, ySplit: 3, topLeftCell: "B4" }];
  sheet.autoFilter = { from: { row: 3, column: 1 }, to: { row: Math.max(3, sheet.rowCount), column: last } };
  data.columns.forEach((col, i) => {
    let width = Math.max(13, Math.min(30, col.label.length + 2));
    for (const row of data.rows.slice(0, 300)) width = Math.max(width, Math.min(45, String(row.values[col.key] ?? "").length + 2));
    sheet.getColumn(i + 1).width = col.key === "matchupMarket" ? Math.max(35, width) : width;
  });
  if (data.rows.length) for (const key of ["minNet", "roi"]) {
    if (indices[key] === undefined) continue;
    const col = columnLetter(indices[key]);
    sheet.addConditionalFormatting({
      ref: `${col}4:${col}${data.rows.length + 3}`,
      rules: [
        { type: "cellIs", operator: "greaterThan", formulae: ["0"], priority: 1,
          style: { font: { color: { argb: "FF17683B" } }, fill: { type: "pattern", pattern: "solid", bgColor: { argb: "FFDDF3E6" } } } },
        { type: "cellIs", operator: "lessThan", formulae: ["0"], priority: 2,
          style: { font: { color: { argb: "FFA42B2B" } }, fill: { type: "pattern", pattern: "solid", bgColor: { argb: "FFFBE1E1" } } } },
      ],
    });
  }
  auditSheet(workbook, "Book_vs_Book_Arbs", data.alertHistory,
    "HISTORICAL / REVIEW REQUIRED. Alert ledger from seen_arbs, not all detected opportunities. " + data.notes);
  auditSheet(workbook, "Scan_Quota_Audit", data.scans,
    "HISTORICAL. Full account-wide scan audit, even for an event-specific export: scan_runs has no event identity. Credit fields are provider counters, not per-scan costs. " + data.notes);
  return Buffer.from(await workbook.xlsx.writeBuffer());
}
