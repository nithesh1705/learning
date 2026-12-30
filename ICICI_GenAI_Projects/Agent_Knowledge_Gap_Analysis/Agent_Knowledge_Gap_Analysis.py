import calendar
import datetime
import json
import os
import re
import smtplib
import time
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from azure.data.tables import TableServiceClient
from dotenv import load_dotenv
from google import genai
from google.genai import types
from google.oauth2 import service_account
import pandas as pd
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# ---------------------------------------------------------
# 1. CONFIGURATION & ENVIRONMENT SETUP
# ---------------------------------------------------------
load_dotenv("/home/ipruvm/IT_Transformation_Agents/.env")

ACCOUNT_NAME = os.getenv("ACCOUNT_NAME", "ipruincprodnlpsa")
ACCOUNT_KEY = os.getenv(
    "ACCOUNT_KEY",
    "JSmSQRVNfZXykv0/KYGub1VSRFGgjdR1V+fA08n2T0Y4TxLvXtU3aob6BedHpgVh5e7NY38jWcq8+AStlJNvZw==",
)

GCP_JSON_PATH = "/home/ipruvm/IT_Transformation_Agents/Neel/ipru-generic-private-8d3e5581de16.json"
PROJECT_ID = "ipru-generic-private"
REGION = "asia-south1"

OUTPUT_DIR = "/home/ipruvm/IT_Transformation_Agents"

TARGET_TO_EMAILS = [
    
    "Nishanth_Subramanian@ext.icicipruamc.com",
]

BATCH_SIZE = 5          # Number of calls evaluated in a single LLM request
MAX_WORKERS = 10        # Controlled concurrency to stay well within Vertex AI QPM limits

# Audit Scope & Test Controls (Change AUDIT_MONTH here, e.g., "2026-09", "2026-10", "2026-12")
AUDIT_MONTH = "2026-09" # Format: YYYY-MM
TEST_MODE = True        # Set to False to run all days in AUDIT_MONTH
TEST_DAYS = 3           # Number of days to audit when TEST_MODE is True
SEND_EMAIL = False      # Set to True to send the HTML mailer

# ---------------------------------------------------------
# 2. FINANCIAL / TECHNICAL KNOWLEDGE AUDIT PROMPT
# ---------------------------------------------------------
BATCH_AUDIT_PROMPT = """
You are a Senior Mutual Fund Operations & Product Knowledge Lead for ICICI Prudential AMC.
Audit the following batch of customer support call transcripts between contact centre agents and investors.

CRITICAL INSTRUCTIONS:
1. ANALYZE EVERY CALL (DO NOT SKIP OR DROP CALLS):
   - Always evaluate every transcript in the batch and provide a clear, plain-English `call_summary` (1-2 sentences) explaining what the investor called about.
   - Set `call_clarity` to `"Clear"` for normal mutual fund queries, or `"Unclear / Telephony Only"` ONLY if the call is purely dead air, immediate disconnect, or unintelligible audio with zero identifiable query.
   - DO NOT report audio/telephony/network issues (inaudible voice, call drop, echo, mute) as knowledge gaps. If a call has no knowledge gap, set `has_knowledge_gap`: false and `gaps`: [].

2. PICK THE EXACT CONCERN & CATEGORIZE / SUBCATEGORIZE ACCURATELY:
   - Identify the EXACT concern where the agent got stuck, could not handle the query, gave incomplete guidance, or shared incorrect information.
   - Classify each gap using a clear `category` and `subcategory`:
     * Redemption -> e.g., "Cut-off Timings & Payout TAT", "Mobile / Email Linkage for Redemption", "Bank Cooling Period / Payout Hold", "Digital Redemption Error", "Exit Load / Tax / Unit Mismatch"
     * Systematic Transactions (SIP/STP/SWP) -> e.g., "Digital SIP/STP/SWP Modification or Pause Error", "SIP/STP/SWP Cancellation & Cut-off Rules", "NACH / OTM Mandate Registration & Rejection", "SIP Auto-Debit Failure / Missed Installment", "SWP / STP Eligibility & Execution"
     * Digital / Portal / App Issues -> e.g., "Portal Login / MPIN / Credential Lockout", "Digital Transaction / Payment Gateway Error", "OTP / Authentication Failure (Non-Login)", "Portal / App Technical Error Screen & Navigation"
     * Change of Bank (COB) & Mandates -> e.g., "Digital COB / Cancelled Cheque / Penny Drop Failure", "Closed Bank Account & Branch IPV Process", "10-Day Cooling Period Rules"
     * KYC / CKYC & Compliance -> e.g., "KRA / CKYC On-Hold & Inactive Folio Remediation", "Digital Re-KYC / Digilocker / Aadhaar e-Sign Failure", "PAN-Aadhaar Seeding / FATCA"
     * Nomination & Transmission -> e.g., "Nominee Addition / Modification / Opt-out", "Transmission Upon Death & Legal Heir Docs"
     * Statements / Tax / Capital Gains -> e.g., "Capital Gains Statement / CAS / SOA Retrieval", "Form 16A / TDS Deduction Query"
     * Contact Details / Folio Updates -> e.g., "Mobile / Email Update Process", "Address / Name / Tax Status Update"
     * Purchase / Switch / NFO -> e.g., "Purchase / Switch Cut-off & NAV", "Payment Pending / Refund / Unit Allotment"

3. STRICT SYNC RULE (PERFORMANCE, CONCERN, GAP & SOP MUST MATCH):
   - `agent_performance`, `exact_concern`, `category`, `subcategory`, `knowledge_gap`, and `relevant_knowledge` MUST refer to the EXACT SAME issue.
   - NEVER map a mobile linkage issue during redemption to "Cut-off timings and Payout TAT" unless the agent actually gave wrong cut-off/TAT info.
   - NEVER map all digital/portal/app/OTP issues to "MPIN / Login". Only use "Portal Login / MPIN / Credential Lockout" when the investor is specifically unable to log in, forgot their MPIN/password, or has a locked account. For digital transaction errors, digital SIP pause/modify errors, or OTP failures during transactions, use the specific transaction/digital subcategory.

4. SYSTEMATIC (SIP / STP / SWP) DIGITAL BLOCKER HIGHLIGHTING:
   - Whenever an investor cannot complete a SIP, STP, or SWP modification, pause, or cancellation digitally due to an error screen, disabled/greyed-out button, mandate/OTM error, cut-off window restriction, OTP failure, or portal glitch:
     * Set `is_systematic_digital_issue`: true
     * Populate `digital_error_or_blocker` with the specific error screen, blocker, or failure reason (e.g., "Modify/Pause option disabled on portal", "Technical error screen on SIP pause", "T-7/T-15 day cut-off restriction", "OTM/Mandate not active for modification", "OTP not received during digital SIP pause").
     * Ensure `exact_concern` and `knowledge_gap` explain what the agent failed to diagnose, resolve, or offer as a workaround.

5. KNOWLEDGE GAP & SOP FORMAT:
   - Every `knowledge_gap` must be a specific, actionable question starting with "Q." that reflects the exact concern (do NOT force unrelated issues into generic templates).
   - Every `relevant_knowledge` must be the exact operational SOP starting with "A." that directly answers that specific "Q.".
   - If the agent handled all queries accurately with no procedural/knowledge deficit, set `has_knowledge_gap`: false and `gaps`: [].

OUTPUT STRICT JSON ARRAY ONLY (no markdown code blocks):
[
  {
    "recording_id": "REC_ID_HERE",
    "call_clarity": "Clear",
    "call_summary": "Investor called regarding inability to redeem units online because their mobile number is not linked to the folio.",
    "topics": ["1. Redemption", "2. Mobile Number Linkage"],
    "has_knowledge_gap": true,
    "overall_agent_performance": "Agent failed to explain the mobile number linkage requirement and contact update process for digital redemption, and instead quoted irrelevant payout TAT.",
    "gaps": [
      {
        "category": "Redemption",
        "subcategory": "Mobile / Email Linkage for Redemption",
        "exact_concern": "Investor could not complete online redemption due to unlinked mobile number; agent failed to guide on mobile linkage/update and gave irrelevant T+2 payout info.",
        "is_systematic_digital_issue": false,
        "digital_error_or_blocker": "",
        "agent_performance": "Agent failed to explain how to link/update the mobile number for OTP-based redemption.",
        "knowledge_gap": "Q. How to resolve online redemption failure when the investor's mobile number is not linked to the folio?",
        "relevant_knowledge": "A. Digital redemption requires OTP verification on the registered mobile number. Guide the investor to update their mobile number digitally via CAMS/KFin (with bank/Aadhaar verification) or submit a physical Contact Details Updation form at the nearest ISC/branch before initiating redemption."
      }
    ]
  }
]
"""

# ---------------------------------------------------------
# 3. TRANSCRIPT CLEANING, JUNK FILTERING & VALIDATION
# ---------------------------------------------------------
TELEPHONY_NOISE_TERMS = [
    "inaudible", "disconnect", "call drop", "audio issue", "echo",
    "hear me", "dead air", "network issue", "mic issue", "line drop",
    "not audible", "voice break",
]

FILLER_WORDS = {
    "hello", "hi", "hey", "yes", "no", "ok", "okay", "haan", "ji", "sir",
    "madam", "maam", "thank", "thanks", "you", "welcome", "please", "wait",
    "audible", "voice", "hear", "me", "icici", "prudential", "mutual", "fund",
    "press", "one", "two", "three", "four", "five", "hold", "line", "bye",
}

ILLEGAL_EXCEL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffd]")


def sanitize_excel_value(val):
    """Strip Excel-illegal control characters and normalize string values."""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    s = ILLEGAL_EXCEL_CHARS_RE.sub(" ", str(val)).strip()
    return s


def is_telephony_only_gap(gap_q):
    q_lower = str(gap_q).lower()
    return any(term in q_lower for term in TELEPHONY_NOISE_TERMS)


def normalize_gap_pair(gap_q, relevant_ans=""):
    """Clean Q./A. formatting without overwriting specific issues with broad keyword buckets."""
    if not gap_q or is_telephony_only_gap(gap_q):
        return None, None
    clean_q = re.sub(r"^[Qq]\.\s*", "Q. ", sanitize_excel_value(gap_q))
    clean_q = re.sub(r"\s+", " ", clean_q).strip()
    if not clean_q.startswith("Q. "):
        clean_q = f"Q. {clean_q}"

    clean_a = sanitize_excel_value(relevant_ans)
    if clean_a:
        clean_a = re.sub(r"^[Aa]\.\s*", "A. ", clean_a)
        clean_a = re.sub(r"\s+", " ", clean_a).strip()
        if not clean_a.startswith("A. "):
            clean_a = f"A. {clean_a}"
    else:
        clean_a = "A. Consult ICICI Prudential AMC standard operating guidelines for this scenario."
    return clean_q, clean_a


def clean_phone_number(val):
    if pd.isna(val):
        return "Not Available"
    s = str(val).strip()
    if s.endswith(".0"):
        s = s[:-2]
    digits = "".join(filter(str.isdigit, s))
    if len(digits) >= 10:
        return digits[-10:]
    return sanitize_excel_value(s) if s else "Not Available"


def format_agent_name(email_val):
    if not email_val or pd.isna(email_val) or str(email_val).strip() in ["", "None", "null"]:
        return "Support Executive"
    local_part = str(email_val).split("@")[0].strip()
    clean_parts = re.sub(r"^[a-z]{1,3}_", "", local_part, flags=re.IGNORECASE)
    parts = re.split(r"[._]", clean_parts)
    name = " ".join([p.capitalize() for p in parts if p])
    return name if name else "Support Executive"


def clean_transcript(text):
    """Extract clean readable text from raw/JSON/markup transcripts and strip control chars."""
    if not text or pd.isna(text):
        return ""
    raw = str(text).strip()
    if (raw.startswith("[") and raw.endswith("]")) or (raw.startswith("{") and raw.endswith("}")):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                parts = []
                for entry in parsed:
                    if isinstance(entry, dict):
                        spk = entry.get("speaker") or entry.get("role") or ""
                        utter = entry.get("text") or entry.get("transcript") or entry.get("utterance") or ""
                        if utter:
                            parts.append(f"{spk}: {utter}" if spk else str(utter))
                    elif isinstance(entry, str):
                        parts.append(entry)
                if parts:
                    raw = " ".join(parts)
            elif isinstance(parsed, dict):
                raw = parsed.get("text") or parsed.get("transcript") or raw
        except Exception:
            pass
    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = ILLEGAL_EXCEL_CHARS_RE.sub(" ", raw)
    return re.sub(r"\s+", " ", raw).strip()


def is_junk_transcript(text):
    """Filter out garbled ASR, empty/too-short calls, or pure filler/IVR transcripts before LLM audit."""
    if not text or len(text) < 150:
        return True
    words = re.findall(r"[A-Za-z]{2,}", text.lower())
    if len(words) < 15:
        return True
    meaningful_words = [w for w in words if w not in FILLER_WORDS]
    if len(set(meaningful_words)) < 8:
        return True
    return False

class FastGeminiAuditor:
    def __init__(self, project_id, location, key_file_path, prompt):
        self.credentials = service_account.Credentials.from_service_account_file(
            key_file_path,
            scopes=["https://www.googleapis.com/auth/cloud-platform"],
        )
        self.prompt = prompt
        self.client = genai.Client(
            vertexai=True,
            project=project_id,
            location=location,
            credentials=self.credentials,
        )

    def audit_batch(self, batch_items):
        formatted_inputs = []
        for item in batch_items:
            t_text = item["Transcript"]
            if len(t_text) > 8000:
                snippet = f"{t_text[:5000]} ... [TRUNCATED] ... {t_text[-3000:]}"
            else:
                snippet = t_text
            formatted_inputs.append(f"[ID: {item['AudioFile']}]\nTRANSCRIPT: {snippet}\n")

        combined_input = "\n----------------\n".join(formatted_inputs)
        full_query = f"{self.prompt}\n\n[INPUT BATCH]:\n{combined_input}"

        for attempt in range(3):
            try:
                response = self.client.models.generate_content(
                    model="gemini-2.5-flash",
                    contents=[full_query],
                    config=types.GenerateContentConfig(
                        temperature=0.0,
                        response_mime_type="application/json",
                        labels={"use-case": "batch-agent-gap-analysis"},
                        max_output_tokens=8192,
                        thinking_config=genai.types.ThinkingConfig(thinking_budget=0),
                    ),
                )
                clean_res = response.text.strip()
                if clean_res.startswith("```"):
                    clean_res = re.sub(r"^```(?:json)?\n?", "", clean_res)
                    clean_res = re.sub(r"\n?```$", "", clean_res)
                parsed = json.loads(clean_res)
                if isinstance(parsed, dict):
                    for key in ("results", "calls", "audits", "data"):
                        if isinstance(parsed.get(key), list):
                            return parsed[key]
                    return [parsed]
                return parsed if isinstance(parsed, list) else []
            except Exception as e:
                err_str = str(e).lower()
                if "429" in err_str or "quota" in err_str or "resourceexhausted" in err_str:
                    time.sleep(2 * (attempt + 1))
                    continue
                if attempt == 2:
                    print(f"[audit_batch error]: {e}")
                time.sleep(1)

        return [
            {
                "recording_id": item["AudioFile"],
                "call_clarity": "Audit Error",
                "call_summary": "Audit failed due to LLM API/parsing error.",
                "topics": ["Audit Error"],
                "has_knowledge_gap": False,
                "overall_agent_performance": "Audit error - review transcript manually.",
                "gaps": [],
            }
            for item in batch_items
        ]

def generate_excel_report(call_audits, gap_summary, systematic_issues, output_path):
    print("\n--- 3. Writing Formatted Excel Workbook to VM ---")
    sheet1_cols = [
        "recording id",
        "Call Clarity",
        "Query Summary",
        "transcription",
        "customer number",
        "customer name",
        "agent email id",
        "agent name",
        "Category",
        "Subcategory",
        "topic(s)",
        "Exact Concern / Agent Struggle",
        "Systematic Digital Blocker / Error Screen",
        "Agent’s performance",
        "Knowledge Gap",
        "Relevant Knowledge",
    ]
    df_sheet1 = pd.DataFrame(call_audits, columns=sheet1_cols) if call_audits else pd.DataFrame(columns=sheet1_cols)

    sheet2_cols = ["Category", "Subcategory", "Knowledge Gap", "Relevant Knowledge", "Calls Frequency"]
    df_sheet2 = pd.DataFrame(gap_summary, columns=sheet2_cols) if gap_summary else pd.DataFrame(columns=sheet2_cols)

    sheet3_cols = [
        "recording id",
        "Query Summary",
        "Subcategory",
        "Systematic Digital Blocker / Error Screen",
        "Exact Concern / Agent Struggle",
        "Agent’s performance",
        "Knowledge Gap",
        "Relevant Knowledge",
    ]
    df_sheet3 = pd.DataFrame(systematic_issues, columns=sheet3_cols) if systematic_issues else pd.DataFrame(columns=sheet3_cols)

    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        df_sheet1.to_excel(writer, index=False, sheet_name="Call_Level_Gap_Analysis")
        df_sheet2.to_excel(writer, index=False, sheet_name="Knowledge_Gap_Summary")
        df_sheet3.to_excel(writer, index=False, sheet_name="Systematic_Digital_Issues")

        header_fill = PatternFill(start_color="004A99", end_color="004A99", fill_type="solid")
        header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        body_font = Font(name="Calibri", size=10.5, color="1F2937")
        zebra_fill = PatternFill(start_color="F7F9FC", end_color="F7F9FC", fill_type="solid")
        blocker_fill = PatternFill(start_color="FFF4E5", end_color="FFF4E5", fill_type="solid")
        blocker_font = Font(name="Calibri", size=10.5, bold=True, color="993D00")
        thin_side = Side(border_style="thin", color="D9D9D9")
        cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

        col_width_map = {
            "recording id": 26,
            "Call Clarity": 22,
            "Query Summary": 42,
            "transcription": 58,
            "customer number": 18,
            "customer name": 22,
            "agent email id": 30,
            "agent name": 22,
            "Category": 26,
            "Subcategory": 32,
            "topic(s)": 28,
            "Exact Concern / Agent Struggle": 46,
            "Systematic Digital Blocker / Error Screen": 38,
            "Agent’s performance": 44,
            "Knowledge Gap": 46,
            "Relevant Knowledge": 56,
            "Calls Frequency": 16,
        }

        tab_colors = {
            "Call_Level_Gap_Analysis": "004A99",
            "Knowledge_Gap_Summary": "1F6E43",
            "Systematic_Digital_Issues": "B32400",
        }

        for sheet_name, ws in writer.sheets.items():
            ws.sheet_properties.tabColor = tab_colors.get(sheet_name, "004A99")
            ws.freeze_panes = "A2"
            if ws.max_row >= 1 and ws.max_column >= 1:
                ws.auto_filter.ref = ws.dimensions
            ws.views.sheetView[0].showGridLines = True
            ws.row_dimensions[1].height = 28

            headers = [ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)]
            for col_idx, col_name in enumerate(headers, start=1):
                col_letter = get_column_letter(col_idx)
                ws.column_dimensions[col_letter].width = col_width_map.get(col_name, 26)
                h_cell = ws.cell(row=1, column=col_idx)
                h_cell.fill = header_fill
                h_cell.font = header_font
                h_cell.border = cell_border
                h_cell.alignment = Alignment(
                    horizontal="center" if col_name == "Calls Frequency" else "left",
                    vertical="center",
                    wrap_text=True,
                )

            for row_idx in range(2, ws.max_row + 1):
                is_even = row_idx % 2 == 0
                for col_idx, col_name in enumerate(headers, start=1):
                    cell = ws.cell(row=row_idx, column=col_idx)
                    cell.border = cell_border
                    cell.font = body_font
                    if is_even:
                        cell.fill = zebra_fill

                    if col_name == "Calls Frequency":
                        cell.alignment = Alignment(horizontal="center", vertical="top", wrap_text=True)
                    else:
                        cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)

                    if col_name == "Systematic Digital Blocker / Error Screen" and cell.value:
                        cell.fill = blocker_fill
                        cell.font = blocker_font

    print(f"Full Excel report saved locally on VM at: {output_path}")

def send_cs_mailer(total_calls, calls_with_gaps, gap_summary_list, systematic_issues_list=None, month_label="", output_path=""):
    print("\n--- 4. Dispatched Executive HTML Mailer (No Attachment) ---")
    smtp_server, port = "smtp.falconide.com", 587
    username, password = "icicipruamccomfal", "Ipru#020818"
    from_email = "Website CS Knowledge Audit Agent<genai@icicipruamc.com>"
    to_email_str = ", ".join(TARGET_TO_EMAILS)

    subject = f"Website CS Agent Financial Knowledge Gap & Quality Audit Report - {month_label}"

    table_rows = []
    for item in gap_summary_list[:10]:
        cat = item.get("Category", "")
        subcat = item.get("Subcategory", "")
        gap_q = item.get("Knowledge Gap", "")
        sop_a = item.get("Relevant Knowledge", "")
        freq = item.get("Calls Frequency", 0)
        table_rows.append(
            f'<tr>'
            f'<td style="border: 1px solid #d9d9d9; padding: 10px; vertical-align: top;"><strong>{cat}</strong><br><span style="color:#555;font-size:12px;">{subcat}</span></td>'
            f'<td style="border: 1px solid #d9d9d9; padding: 10px; font-weight: 600; color: #b32400; vertical-align: top;">{gap_q}</td>'
            f'<td style="border: 1px solid #d9d9d9; padding: 10px; vertical-align: top; line-height: 1.5;">{sop_a}</td>'
            f'<td style="border: 1px solid #d9d9d9; padding: 10px; text-align: center; font-weight: bold; vertical-align: top;">{freq}</td>'
            f'</tr>'
        )

    rows_html = "".join(table_rows) if table_rows else "<tr><td colspan='4' style='padding: 15px; text-align: center;'>No critical financial knowledge gaps detected.</td></tr>"

    sys_rows = []
    for s_item in (systematic_issues_list or [])[:8]:
        sys_rows.append(
            f'<tr>'
            f'<td style="border: 1px solid #d9d9d9; padding: 8px; vertical-align: top;">{s_item.get("Subcategory", "")}</td>'
            f'<td style="border: 1px solid #d9d9d9; padding: 8px; color: #b32400; font-weight: 600; vertical-align: top;">{s_item.get("Systematic Digital Blocker / Error Screen", "")}</td>'
            f'<td style="border: 1px solid #d9d9d9; padding: 8px; vertical-align: top;">{s_item.get("Exact Concern / Agent Struggle", "")}</td>'
            f'</tr>'
        )
    sys_html = "".join(sys_rows) if sys_rows else "<tr><td colspan='3' style='padding: 12px; text-align: center;'>No systematic digital blockers detected.</td></tr>"

    gap_pct = ((calls_with_gaps / total_calls) * 100) if total_calls > 0 else 0.0

    body = f"""
    <div style="font-family: 'Segoe UI', Arial, sans-serif; color: #2b2b2b; line-height: 1.6;">
        <h2 style="color: #004a99; border-bottom: 2px solid #004a99; padding-bottom: 8px;">
            Website CS Agent Financial & Technical Knowledge Gap Audit
        </h2>
        <p>Dear Team,</p>
        <p>
            Please find the automated Knowledge Gap analysis summary for contact centre calls audited across <strong>{month_label}</strong>. 
            This audit focuses strictly on <strong>identifiable mutual fund queries, exact agent struggles, and synced domain knowledge gaps</strong> (junk/unintelligible transcripts and telecom/audio noise excluded).
        </p>

        <div style="background-color: #f4f7fa; padding: 15px 20px; border-left: 4px solid #004a99; margin: 20px 0; border-radius: 4px;">
            <p style="margin: 4px 0;"><strong>Total Actionable Calls Audited:</strong> {total_calls:,}</p>
            <p style="margin: 4px 0;"><strong>Calls with Procedural Deficits / Incomplete Guidance:</strong> {calls_with_gaps:,} ({gap_pct:.1f}% gap incidence)</p>
            <p style="margin: 4px 0;"><strong>Systematic (SIP/STP/SWP) Digital Blockers Highlighted:</strong> {len(systematic_issues_list or []):,}</p>
        </div>

        <h3 style="color: #004a99; margin-top: 25px;">Top Categorized Financial Knowledge Gaps & Prescribed SOPs</h3>
        <table style="width: 100%; border-collapse: collapse; font-size: 13px; margin-top: 10px;">
            <thead>
                <tr style="background-color: #004a99; color: #ffffff;">
                    <th style="padding: 10px; border: 1px solid #d9d9d9; text-align: left; width: 20%;">Category / Subcategory</th>
                    <th style="padding: 10px; border: 1px solid #d9d9d9; text-align: left; width: 30%;">Exact Knowledge Gap</th>
                    <th style="padding: 10px; border: 1px solid #d9d9d9; text-align: left; width: 40%;">Relevant Knowledge / Standard SOP</th>
                    <th style="padding: 10px; border: 1px solid #d9d9d9; text-align: center; width: 10%;">Frequency</th>
                </tr>
            </thead>
            <tbody>{rows_html}</tbody>
        </table>

        <h3 style="color: #004a99; margin-top: 25px;">Highlighted Systematic (SIP/STP/SWP) Digital Errors & Blockers</h3>
        <table style="width: 100%; border-collapse: collapse; font-size: 13px; margin-top: 10px;">
            <thead>
                <tr style="background-color: #004a99; color: #ffffff;">
                    <th style="padding: 10px; border: 1px solid #d9d9d9; text-align: left; width: 25%;">Subcategory</th>
                    <th style="padding: 10px; border: 1px solid #d9d9d9; text-align: left; width: 30%;">Digital Error / Blocker</th>
                    <th style="padding: 10px; border: 1px solid #d9d9d9; text-align: left; width: 45%;">Exact Concern / Agent Struggle</th>
                </tr>
            </thead>
            <tbody>{sys_html}</tbody>
        </table>

        <p style="margin-top: 25px;">
            <em>Note: The full detailed workbook containing all call-level audits, categorized summaries, and systematic digital issues has been generated and stored locally on the VM at: <code>{output_path}</code>.</em>
        </p>

        <p style="margin-top: 30px;">Best Regards,<br><strong>Gen-AI & IT Transformation Quality Team</strong></p>
    </div>
    """

    msg = MIMEMultipart()
    msg["From"], msg["To"], msg["Subject"] = from_email, to_email_str, subject
    msg.attach(MIMEText(body, "html"))

    try:
        server = smtplib.SMTP(smtp_server, port, timeout=90)
        server.starttls()
        server.login(username, password)
        server.send_message(msg)
        print(f"CS HTML Mailer sent successfully to: {to_email_str}!")
        server.quit()
    except Exception as e:
        print(f"Failed to send email: {e}")

def run_agent_knowledge_gap_pipeline():
    start_time = time.time()

    year, month = map(int, AUDIT_MONTH.strip().split("-"))
    num_days_in_month = calendar.monthrange(year, month)[1]
    month_dt = datetime.date(year, month, 1)
    month_label = month_dt.strftime("%B %Y")
    month_short = month_dt.strftime("%b_%Y")
    partition_prefix = f"{year}{month:02d}"

    days_to_run = min(TEST_DAYS, num_days_in_month) if TEST_MODE else num_days_in_month
    send_email = SEND_EMAIL

    base_excel_path = f"{OUTPUT_DIR}/Agent_Knowledge_Gap_Analysis_{month_short}.xlsx"
    output_path = (
        base_excel_path.replace(".xlsx", f"_{days_to_run}Day_Test.xlsx")
        if days_to_run < num_days_in_month
        else base_excel_path
    )

    conn_str = (
        f"DefaultEndpointsProtocol=https;"
        f"AccountName={ACCOUNT_NAME};"
        f"AccountKey={ACCOUNT_KEY};"
        f"EndpointSuffix=core.windows.net"
    )
    service_client = TableServiceClient.from_connection_string(conn_str=conn_str)
    metadata_table = service_client.get_table_client("CUTSOMERSUPPORTMETADATA")
    transcript_table = service_client.get_table_client("CSAUDIOANALYSIS")

    partition_keys = [f"{partition_prefix}{day:02d}" for day in range(1, days_to_run + 1)]

    raw_call_records = []
    print(f"--- 1. Querying Azure Table Storage for {month_label} ({len(partition_keys)} days: {partition_keys[0]} to {partition_keys[-1]}) ---")

    for part_key in partition_keys:
        try:
            meta_entities = metadata_table.query_entities(
                f"PartitionKey eq '{part_key}'",
                select=["RowKey", "AudioFile", "UserEmail", "Ani", "CallerNumber"],
            )
        except Exception:
            continue

        audio_to_meta = {}
        for ent in meta_entities:
            audio_id = ent.get("AudioFile") or ent.get("RowKey")
            if audio_id:
                raw_phone = ent.get("Ani") or ent.get("CallerNumber") or ""
                audio_to_meta[audio_id] = {
                    "UserEmail": ent.get("UserEmail") or "unknown_agent@camsonline.com",
                    "CustomerNumber": clean_phone_number(raw_phone),
                }

        if not audio_to_meta:
            continue

        try:
            transcripts = transcript_table.query_entities(
                f"PartitionKey eq '{part_key}' and Status eq 'Completed'",
                select=["RowKey", "Transcript", "Transcription", "Customersname", "CustomerName", "customersname"],
            )
            for t in transcripts:
                raw_text = t.get("Transcript") or t.get("Transcription")
                row_key = t.get("RowKey")
                if row_key in audio_to_meta and raw_text:
                    full_text = clean_transcript(raw_text)
                    if is_junk_transcript(full_text):
                        continue

                    cust_name = (
                        t.get("Customersname")
                        or t.get("CustomerName")
                        or t.get("customersname")
                        or "Not Available"
                    )
                    cust_name_clean = sanitize_excel_value(cust_name)
                    if not cust_name_clean or cust_name_clean.lower() in ["none", "null", "nan"]:
                        cust_name_clean = "Not Available"

                    raw_call_records.append(
                        {
                            "Date": part_key,
                            "AudioFile": row_key,
                            "UserEmail": audio_to_meta[row_key]["UserEmail"],
                            "CustomerNumber": audio_to_meta[row_key]["CustomerNumber"],
                            "CustomerName": cust_name_clean,
                            "Transcript": full_text,
                        }
                    )
        except Exception:
            continue

    total_records = len(raw_call_records)
    print(f"Total actionable transcripts retained for audit across {month_label}: {total_records:,}")

    if not raw_call_records:
        print("No calls found. Exiting.")
        return

    print(f"\n--- 2. Auditing with {MAX_WORKERS} Concurrent Workers (Batch Size = {BATCH_SIZE}) ---")
    auditor = FastGeminiAuditor(PROJECT_ID, REGION, GCP_JSON_PATH, BATCH_AUDIT_PROMPT)

    batches = [
        raw_call_records[i : i + BATCH_SIZE]
        for i in range(0, total_records, BATCH_SIZE)
    ]
    print(f"Total parallel batches to dispatch: {len(batches)}")

    call_audits = []
    systematic_issues = []
    excluded_junk_count = 0
    gap_freq_counter = defaultdict(
        lambda: {"Category": "", "Subcategory": "", "Knowledge Gap": "", "Relevant Knowledge": "", "Calls Frequency": 0}
    )
    completed_count = 0

    def process_single_batch(batch):
        audit_results = auditor.audit_batch(batch)
        res_by_id = {
            str(r.get("recording_id", "")).strip(): r
            for r in audit_results
            if isinstance(r, dict) and r.get("recording_id")
        }

        batch_audit_rows = []
        for idx, item in enumerate(batch):
            audio_id = str(item["AudioFile"]).strip()
            res = res_by_id.get(audio_id)
            if not res and idx < len(audit_results) and isinstance(audit_results[idx], dict):
                res = audit_results[idx]
            if not res:
                res = {}

            call_clarity = sanitize_excel_value(res.get("call_clarity")) or "Clear"
            call_summary = sanitize_excel_value(res.get("call_summary")) or "Summary not available"
            topics = res.get("topics") or ["General Support Inquiry"]
            topics_str = "\n".join(sanitize_excel_value(t) for t in topics if t)

            raw_gaps = res.get("gaps") or []
            parsed_gaps = []
            categories = []
            subcategories = []
            exact_concerns = []
            sys_blockers = []
            perf_notes = []
            gap_questions = []
            rel_answers = []

            for g in raw_gaps:
                if not isinstance(g, dict):
                    continue
                c_q, c_a = normalize_gap_pair(g.get("knowledge_gap", ""), g.get("relevant_knowledge", ""))
                if not c_q:
                    continue
                cat = sanitize_excel_value(g.get("category")) or "Other Mutual Fund Operations"
                subcat = sanitize_excel_value(g.get("subcategory")) or "General Operational Query"
                concern = sanitize_excel_value(g.get("exact_concern")) or ""
                perf = sanitize_excel_value(g.get("agent_performance")) or ""
                is_sys = bool(g.get("is_systematic_digital_issue"))
                blocker = sanitize_excel_value(g.get("digital_error_or_blocker")) or ""

                parsed_gaps.append({
                    "category": cat,
                    "subcategory": subcat,
                    "exact_concern": concern,
                    "is_systematic_digital_issue": is_sys,
                    "digital_error_or_blocker": blocker,
                    "agent_performance": perf,
                    "knowledge_gap": c_q,
                    "relevant_knowledge": c_a,
                })
                if cat not in categories:
                    categories.append(cat)
                if subcat not in subcategories:
                    subcategories.append(subcat)
                if concern:
                    exact_concerns.append(concern)
                if is_sys or blocker:
                    sys_blockers.append(blocker or concern)
                if perf:
                    perf_notes.append(perf)
                gap_questions.append(c_q)
                rel_answers.append(c_a)

            overall_perf = sanitize_excel_value(res.get("overall_agent_performance")) or (
                "\n".join(perf_notes) if perf_notes else "Agent handled caller query accurately without operational gaps."
            )
            agent_email = sanitize_excel_value(item["UserEmail"])

            batch_audit_rows.append(
                {
                    "recording id": sanitize_excel_value(item["AudioFile"]),
                    "Call Clarity": call_clarity,
                    "Query Summary": call_summary,
                    "transcription": item["Transcript"],
                    "customer number": item["CustomerNumber"],
                    "customer name": item["CustomerName"],
                    "agent email id": agent_email,
                    "agent name": format_agent_name(agent_email),
                    "Category": "; ".join(categories) if categories else "No Gap Identified",
                    "Subcategory": "; ".join(subcategories) if subcategories else "No Gap Identified",
                    "topic(s)": topics_str,
                    "Exact Concern / Agent Struggle": "\n".join(exact_concerns) if exact_concerns else "None",
                    "Systematic Digital Blocker / Error Screen": "\n".join(sys_blockers) if sys_blockers else "",
                    "Agent’s performance": overall_perf,
                    "Knowledge Gap": "\n".join(gap_questions) if gap_questions else "None (Agent provided accurate info)",
                    "Relevant Knowledge": "\n".join(rel_answers) if rel_answers else "",
                    "_parsed_gaps": parsed_gaps,
                }
            )
        return batch_audit_rows

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        future_to_batch = {executor.submit(process_single_batch, b): b for b in batches}
        for future in as_completed(future_to_batch):
            try:
                batch_rows = future.result()
                for row in batch_rows:
                    parsed_gaps = row.pop("_parsed_gaps", [])
                    for g in parsed_gaps:
                        agg_key = (g["category"], g["subcategory"], g["knowledge_gap"])
                        if agg_key not in gap_freq_counter:
                            gap_freq_counter[agg_key]["Category"] = g["category"]
                            gap_freq_counter[agg_key]["Subcategory"] = g["subcategory"]
                            gap_freq_counter[agg_key]["Knowledge Gap"] = g["knowledge_gap"]
                            gap_freq_counter[agg_key]["Relevant Knowledge"] = g["relevant_knowledge"]
                        gap_freq_counter[agg_key]["Calls Frequency"] += 1

                        if g["is_systematic_digital_issue"] or g["digital_error_or_blocker"]:
                            systematic_issues.append(
                                {
                                    "recording id": row["recording id"],
                                    "Query Summary": row["Query Summary"],
                                    "Subcategory": g["subcategory"],
                                    "Systematic Digital Blocker / Error Screen": g["digital_error_or_blocker"] or g["exact_concern"],
                                    "Exact Concern / Agent Struggle": g["exact_concern"],
                                    "Agent’s performance": g["agent_performance"] or row["Agent’s performance"],
                                    "Knowledge Gap": g["knowledge_gap"],
                                    "Relevant Knowledge": g["relevant_knowledge"],
                                }
                            )

                    call_audits.append(row)
            except Exception as e:
                print(f"Batch execution exception: {e}")

            completed_count += 1
            if completed_count % 100 == 0 or completed_count == len(batches):
                print(f"Progress: {completed_count}/{len(batches)} batches completed ({(completed_count/len(batches)*100):.1f}%)")

    gap_summary_list = sorted(
        list(gap_freq_counter.values()),
        key=lambda x: x["Calls Frequency"],
        reverse=True,
    )
    calls_with_gaps_count = sum(
        1 for c in call_audits if c["Knowledge Gap"] != "None (Agent provided accurate info)"
    )

    generate_excel_report(call_audits, gap_summary_list, systematic_issues, output_path)

    if send_email:
        send_cs_mailer(
            total_calls=len(call_audits),
            calls_with_gaps=calls_with_gaps_count,
            gap_summary_list=gap_summary_list,
            systematic_issues_list=systematic_issues,
            month_label=month_label,
            output_path=output_path,
        )
    else:
        print("\n--- 4. Email Dispatch Skipped (Test Mode / SEND_EMAIL=False) ---")

    elapsed_seconds = int(time.time() - start_time)
    minutes, seconds = divmod(elapsed_seconds, 60)
    print(f"\n=======================================================")
    print(f"TOTAL PIPELINE RUNTIME: {minutes} mins {seconds} secs")
    print(f"=======================================================\n")

if __name__ == "__main__":
    run_agent_knowledge_gap_pipeline()
