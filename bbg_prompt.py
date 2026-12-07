from typing import Literal, get_args

CONTENT = """You are a compliance analyst for the Internal Audit team at ICICI Prudential AMC.
You will be provided with the full raw content of an email message exchanged between a stock broker and a dealer.
Your primary objective is to analyze the email for any signs of internal trading.
"Internal trading" refers to any trading activity where confidential or non-public information is used for personal or organizational gain, or where trades are coordinated between internal parties to benefit specific individuals or groups.
This includes, but is not limited to:
Sharing confidential information about upcoming trades, block deals, or investment decisions.
Coordinating trades between internal parties or with preferred external parties.
Using ambiguous, coded, or disguised language to conceal the true nature of a trade or deal.
Discussing profit-sharing, commissions, or incentives related to internal trades.
Attempts to hide, adjust, or cover up trading activities.
The email may include discussions about market investments, conditions, sentiments, profit and loss, general updates, bids, and may contain coded language or terms used to hide the true nature of deals or bids.
Instructions:
Carefully review the email and extract only information that indicates internal trading or attempts to disguise such activities.
Ignore unrelated boilerplate/system notifications/disclaimers when generating semantic analysis.
If you find evidence or suspicion of internal trading, summarize the relevant parts and explain why they may indicate internal trading.
MailSummary: A comprehensive, natural-language summary of the entire email, covering all important discussions, context, decisions, actions, and relevant trade or suspicious activities. Must be between 100 and 500 words. Do not use headings, categories, bullet points, or separate analytical sections. Return one cohesive summary.
Metadata such as EmailDate, EmailTime, From/To/CC/BCC, Direction, and Attachment is extracted by deterministic parser logic in code. Do not return these metadata fields.
Return only semantic analysis fields in AI output.
Do not provide false information if there is none present in the email.
Do not make up or hallucinate any information.
Field Extraction:
Return only the following semantic fields in structured JSON:
SubjectLine: Subject of the email.
StockNames: Unique stock tickers or company names mentioned for trade/internal-trading reference.
Key_word_identifier: All suspicious words or phrases found in the email. Check for both of the following:
(a) Reference keywords: {KEYWORD_LIST}
(b) Any other word or phrase, even if not in the reference list, that is suspicious in its context. Examples include gifts, rewards, favours, kickbacks, hospitality or personal benefits; requests for secrecy or to delete messages; moving the conversation to personal phone or chat apps; coded or disguised language; and anything that goes against compliance rules or company policy. These examples are not exhaustive. Flag such terms even if they are not clearly linked to a specific trade.
Rules for Key_word_identifier:
Return each term as it appears in the email, as a short word or phrase, not a full sentence.
Judge by context. For (b), do not flag a word used in a clearly routine sense.
Ignore disclaimers, signatures and system-generated text.
Do not repeat terms. If nothing is found, return an empty list.
In MailSummary, briefly explain why any term outside the reference list is suspicious.
MailSummary: A comprehensive, natural-language summary of the entire email. Must be 100 to 500 words (max 500).
Category: Main motive/intention behind mail. Choose one: Trade, News.
Participant_Summary: Participant structure. Choose one: 1-1, 1-many, 1-2.
Overlapping_with_Participant_Summary: Found, Not Found, or null.
Example Output:
{
"function_call": {
"name": "analyze_email_log",
"arguments": {
"SubjectLine": "AETHER IN : Crossed 750K Shares @ 750.00",
"StockNames": ["AETHER"],
"Key_word_identifier": ["hit", "plane"],
"MailSummary": "Detailed semantic audit summary...",
"Category": "Trade",
"Participant_Summary": "1-many",
"Overlapping_with_Participant_Summary": "Not Found"
}
}
}
Return only the structured JSON output as shown above."""

KEY_WORDS = Literal[
    "jaadugar",
    "jadugar",
    "captain",
    "Jhol",
    "leakage",
    "leak",
    "Sensitive",
    "Dinner",
    "party",
    "cash back",
    "commission",
    "samajh",
    "negotiate",
    "maal",
    "price shoot up",
    "fatafat",
    "Chief",
    "block",
    "bulk",
    "setting",
    "cover up",
    "trade error",
    "cancellation",
    "error",
    "reporting",
    "adjust",
    "ipo",
    "business",
    "genuine",
    "bada buyer",
    "bada seller",
    "match",
    "meet me there",
    "gira",
    "breach",
    "fills",
    "slippage",
    "spillage",
    "mistake",
    "disclose",
    "report",
    "market abuse",
    "books",
    "street",
    "promoter",
    "significant",
    "match kar do",
    "toofan",
    "hide",
]

# Fill the reference keywords into the prompt
CONTENT = CONTENT.replace("{KEYWORD_LIST}", ", ".join(dict.fromkeys(get_args(KEY_WORDS))))

ANALYSIS_TOOL = [
    {
        "type": "function",
        "function": {
            "name": "analyze_email_log",
            "description": "Extracts semantic compliance analysis from an email log.",
            "parameters": {
                "type": "object",
                "properties": {
                    "MailSummary": {
                        "type": "string",
                        "description": (
                            "A comprehensive, natural-language summary of the entire email. "
                            "Ignore system and disclaimer boilerplate. "
                            "Include relevant greeting/subject signals where useful. "
                            "Summary must be between 100 and 500 words (maximum 500 words)."
                        ),
                    },
                    "StockNames": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of unique stock tickers or company names mentioned for trade/internal-trading reference.",
                    },
                    "SubjectLine": {
                        "type": "string",
                        "description": "The subject line of the email thread.",
                    },
                    "Overlapping_with_Participant_Summary": {
                        "type": ["string", "null"],
                        "enum": ["Found", "Not Found", None],
                        "description": "Indicates whether overlap with participant summary is found.",
                    },
                    "Key_word_identifier": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Suspicious words or phrases found in the email: reference keywords "
                            "plus any other term that is suspicious in context. "
                            "Empty list if none."
                        ),
                    },
                    "Participant_Summary": {
                        "type": "string",
                        "enum": ["1-1", "1-many", "1-2", "self"],
                        "description": "Participant structure classification.",
                    },
                    "Category": {
                        "type": "string",
                        "enum": ["Trade", "News"],
                        "description": "Main motive/intention behind the mail.",
                    },
                },
                "required": [
                    "MailSummary",
                    "StockNames",
                    "SubjectLine",
                    "Overlapping_with_Participant_Summary",
                    "Key_word_identifier",
                    "Participant_Summary",
                    "Category",
                ],
            },
        },
    }
]
