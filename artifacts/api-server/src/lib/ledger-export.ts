import ExcelJS from "exceljs";
import { safeDelimited } from "./comparison-export";

export interface LedgerReport {
  year: number;
  timezone: string;
  notes: string;
  columns: string[];
  rows: Record<string, string>[];
  summaries: Record<string, string>[];
  audits: Record<string, Record<string, unknown>[]>;
}

/** Python owns all totals and Decimal conversions. JS only serializes cells. */
export function ledgerCsv(report: LedgerReport): string {
  const quote = (value: unknown) => `"${safeDelimited(value).replace(/"/g, '""')}"`;
  const rows = [...report.rows, ...report.summaries];
  // Even an empty year carries explicit assumptions, never a bare header.
  if (!rows.length) rows.push({
    recordType: "no_transactions", year: String(report.year), timezone: report.timezone, assumptions: report.notes,
  });
  return "\uFEFF" + [report.columns.map(quote).join(","),
    ...rows.map(r => report.columns.map(k => quote(r[k])).join(","))].join("\r\n") + "\r\n";
}

export async function ledgerWorkbook(report: LedgerReport): Promise<Buffer> {
  const wb = new ExcelJS.Workbook();
  wb.creator = "Parlay NJ Arb Scanner — Tax preparation only";
  const notes = wb.addWorksheet("Read_First");
  notes.addRows([
    ["Tax preparation only — not a filed return or definitive tax determination"],
    ["Year", report.year], ["IANA timezone", report.timezone], ["Assumptions", report.notes],
    ["Money", "Cents are exact integer strings; USD columns are exact Decimal strings. No spreadsheet recalculation."],
    ["Review", "Have a qualified tax professional approve treatment, timing and filing; retain original statements."],
    ["Completeness", "Owner-entered accounts, not synchronized or provider-verified balances."],
  ]);
  notes.getColumn(1).width = 24;
  notes.getColumn(2).width = 100;
  notes.eachRow(row => { row.alignment = { wrapText: true, vertical: "top" }; row.height = 55; });
  const add = (name: string, records: Record<string, unknown>[], keys?: string[]) => {
    const sheet = wb.addWorksheet(name);
    const columns = keys ?? [...new Set(records.flatMap(r => Object.keys(r)))];
    sheet.addRow(columns.length ? columns : ["status"]);
    sheet.getRow(1).font = { bold: true };
    for (const record of records) {
      // Strings remain strings in XLSX (never formulas or inferred hyperlinks).
      sheet.addRow(columns.map(k => {
        const value = record[k];
        return value == null ? "" : safeDelimited(typeof value === "object" ? JSON.stringify(value) : String(value));
      }));
    }
    if (!records.length) sheet.addRow(["No records for this selection."]);
    sheet.views = [{ state: "frozen", ySplit: 1 }];
    sheet.columns.forEach(c => { c.width = 24; });
    sheet.autoFilter = { from: { row: 1, column: 1 }, to: { row: Math.max(2, sheet.rowCount), column: Math.max(1, columns.length) } };
  };
  add("Actual_Transactions", report.rows, report.columns);
  add("Platform_Category_Totals", report.summaries, report.columns);
  for (const [name, rows] of Object.entries(report.audits)) add(name, rows);
  return Buffer.from(await wb.xlsx.writeBuffer());
}
