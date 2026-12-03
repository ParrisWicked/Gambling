import { test } from "node:test";
import assert from "node:assert/strict";
import ExcelJS from "exceljs";
import { positionsTaxWorkbook } from "../src/lib/positions-tax-export";

test("positions tax workbook keeps amounts numeric and user text inert", async () => {
  const csv = [
    "date,record_type,account,platform,position_type,event,market,selection,outcome,tax_category,tax_category_reviewed,stake_cents,fee_cents,gross_payout_cents,proceeds_cents,cost_basis_cents,gross_winnings_cents,gross_losses_cents,cash_flow_cents,evidence_reference,assumptions",
    "2026-06-01T12:00:00-04:00,position,'=HYPERLINK(1),sportsbook,sportsbook_bet,Game,moneyline,Home,win,unknown,True,2500,100,4000,4000,2500,1500,0,,statement.pdf,Not advice",
  ].join("\n");
  const workbook = new ExcelJS.Workbook();
  await workbook.xlsx.load(await positionsTaxWorkbook(csv, 2026, "America/New_York"));
  const sheet = workbook.getWorksheet("Tax preparation");
  assert.ok(sheet);
  assert.equal(sheet.getCell("A1").text, "Tax-preparation records");
  assert.equal(sheet.getCell("A2").text.includes("Confirm against statements"), true);
  assert.equal(sheet.getCell("C5").value, "'=HYPERLINK(1)");
  assert.equal(sheet.getCell("L5").value, 2500);
  assert.equal(sheet.getCell("Q5").value, 1500);
  assert.equal(sheet.getCell("K5").value, true);
  assert.ok(sheet.views.some(view => view.state === "frozen" && view.ySplit === 4));
});
