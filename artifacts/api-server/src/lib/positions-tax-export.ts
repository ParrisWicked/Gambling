import ExcelJS from "exceljs";

const NUMERIC = new Set([
  "stake_cents", "fee_cents", "gross_payout_cents", "proceeds_cents",
  "cost_basis_cents", "gross_winnings_cents", "gross_losses_cents", "cash_flow_cents",
]);

function parseCsv(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const char = text[i];
    if (quoted && char === '"' && text[i + 1] === '"') { cell += '"'; i++; }
    else if (char === '"') quoted = !quoted;
    else if (!quoted && char === ",") { row.push(cell); cell = ""; }
    else if (!quoted && (char === "\n" || char === "\r")) {
      if (char === "\r" && text[i + 1] === "\n") i++;
      row.push(cell); rows.push(row); row = []; cell = "";
    } else cell += char;
  }
  if (cell.length || row.length) { row.push(cell); rows.push(row); }
  return rows.filter((cells) => cells.some(Boolean));
}

export async function positionsTaxWorkbook(csv: string, year: number, timezone: string): Promise<Buffer> {
  const [header = [], ...records] = parseCsv(csv);
  const workbook = new ExcelJS.Workbook();
  workbook.creator = "Parlay NJ Arb Scanner";
  workbook.created = new Date();
  workbook.subject = `Tax-preparation records for ${year} (${timezone})`;
  workbook.description = "Manual records only. Not a tax determination or filed return.";
  const sheet = workbook.addWorksheet("Tax preparation");
  sheet.addRow(["Tax-preparation records", year, `Timezone: ${timezone}`]);
  sheet.addRow(["Manual actual records only. Confirm against statements; obtain professional tax review before filing."]);
  sheet.addRow([]);
  sheet.addRow(header);
  sheet.views = [{ state: "frozen", ySplit: 4 }];
  sheet.autoFilter = { from: { row: 4, column: 1 }, to: { row: 4, column: header.length } };
  sheet.getRow(4).font = { bold: true, color: { argb: "FFFFFFFF" } };
  sheet.getRow(4).fill = { type: "pattern", pattern: "solid", fgColor: { argb: "FF173C49" } };
  for (const record of records) {
    const values = header.map((name, index) => {
      const value = record[index] ?? "";
      if (NUMERIC.has(name) && /^-?\d+$/.test(value)) return Number(value);
      if (name === "tax_category_reviewed") return value.toLowerCase() === "true";
      return value;
    });
    sheet.addRow(values);
  }
  for (let index = 0; index < header.length; index++) {
    const name = header[index];
    const column = sheet.getColumn(index + 1);
    column.width = Math.min(36, Math.max(14, name.length + 2));
    if (NUMERIC.has(name)) {
      for (let row = 5; row <= sheet.rowCount; row++) {
        sheet.getCell(row, index + 1).numFmt = '#,##0;[Red]-#,##0';
      }
    }
  }
  return Buffer.from(await workbook.xlsx.writeBuffer());
}
