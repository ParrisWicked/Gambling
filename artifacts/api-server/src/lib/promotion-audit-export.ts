type PromotionAuditPacket = {
  packetType: string;
  packetVersion: number;
  generatedAt: string;
  estimateClassification: string;
  quoteClassification: string;
  textEncodingNote: string;
  promotion: {
    id: string;
    version: number;
    status: string;
    sourceText: string;
    payload: unknown;
    createdAt: string;
    updatedAt: string;
  };
  reviews: unknown[];
  calculations: unknown[];
};

const HEADERS = [
  "packetType",
  "packetVersion",
  "generatedAt",
  "estimateClassification",
  "quoteClassification",
  "textEncodingNote",
  "promotionId",
  "currentVersion",
  "currentStatus",
  "sourceText",
  "reviewedFieldsJson",
  "reviewHistoryJson",
  "calculationHistoryJson",
];

function spreadsheetSafe(value: string): string {
  return /^[\s\uFEFF]*[=+\-@]/u.test(value) ? `'${value}` : value;
}

function csvCell(value: unknown): string {
  const text = typeof value === "string" ? value : JSON.stringify(value) ?? "";
  return `"${spreadsheetSafe(text).replaceAll('"', '""')}"`;
}

export function buildPromotionAuditCsv(packet: PromotionAuditPacket): string {
  const row = [
    packet.packetType,
    packet.packetVersion,
    packet.generatedAt,
    packet.estimateClassification,
    packet.quoteClassification,
    packet.textEncodingNote,
    packet.promotion.id,
    packet.promotion.version,
    packet.promotion.status,
    packet.promotion.sourceText,
    packet.promotion.payload,
    packet.reviews,
    packet.calculations,
  ];
  return `\uFEFF${HEADERS.join(",")}\r\n${row.map(csvCell).join(",")}\r\n`;
}
