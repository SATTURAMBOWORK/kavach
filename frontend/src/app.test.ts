import { describe, expect, it } from "vitest";
import { newCaseId } from "./api";
import { CHECK_NAMES, SCAM_TYPES, translate } from "./i18n";
import { createSSEParser, type SSEEvent } from "./sse";

describe("SSE parser", () => {
  it("handles events split across chunks, CRLF and multi-line data", () => {
    const got: SSEEvent[] = [];
    const feed = createSSEParser((e) => got.push(e));
    feed('event: step\ndata: {"step":');
    feed('"checking"}\n\n: keep-alive\n\nevent: explanation\r\ndata: a\r\ndata: b\r\n\r\n');
    feed("data: no event name\n\n");
    expect(got).toEqual([
      { event: "step", data: '{"step":"checking"}' },
      { event: "explanation", data: "a\nb" },
      { event: "message", data: "no event name" },
    ]);
  });

  it("keeps an unfinished event until it completes", () => {
    const got: SSEEvent[] = [];
    const feed = createSSEParser((e) => got.push(e));
    feed("event: done\ndata: {}\n");
    expect(got).toEqual([]);
    feed("\n");
    expect(got).toHaveLength(1);
  });
});

describe("translations", () => {
  it("fills placeholders in both languages", () => {
    expect(translate("en", "sureness", { pct: 95 })).toBe("How sure Kavach is: 95%");
    expect(translate("hi", "sureness", { pct: 95 })).toContain("95%");
  });

  it("names every scam type the backend can return", () => {
    const backend = [
      "fake_kyc", "digital_arrest", "task_job", "fake_courier", "upi_refund", "investment",
      "lottery", "electricity_bill", "sextortion", "loan_app", "fake_customer_care", "other",
    ];
    expect(Object.keys(SCAM_TYPES).sort()).toEqual(backend.sort());
    for (const names of [...Object.values(SCAM_TYPES), ...Object.values(CHECK_NAMES)]) {
      expect(names.en && names.hi).toBeTruthy();
    }
  });
});

describe("newCaseId", () => {
  it("makes random v4 UUIDs", () => {
    const id = newCaseId();
    expect(id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    expect(newCaseId()).not.toBe(id);
  });
});
