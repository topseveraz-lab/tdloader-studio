"""
Apple iOS Shortcut (.shortcut) generator & remote AEA1 signer for TDLoader Studio.
Generates a genuine, Apple-signed .shortcut file that imports with 1 tap on iOS 15-18+.
"""
import plistlib
import uuid
from typing import Dict, Tuple

import requests

SIGN_API_URL = "https://sign.shortcuty.app/api/v1/sign"

# In-memory cache: (api_url, mode) -> signed AEA1 bytes
_SIGNED_CACHE: Dict[Tuple[str, str], bytes] = {}


def _text_token_string(text: str) -> dict:
    return {
        "Value": {"string": text},
        "WFSerializationType": "WFTextTokenString",
    }


def _var_token_string(attachment: dict) -> dict:
    return {
        "Value": {
            "attachmentsByRange": {"{0, 1}": attachment},
            "string": "\ufffc",
        },
        "WFSerializationType": "WFTextTokenString",
    }


def _action_output_attachment(output_uuid: str, output_name: str) -> dict:
    return {
        "Value": {
            "OutputName": output_name,
            "OutputUUID": output_uuid,
            "Type": "ActionOutput",
        },
        "WFSerializationType": "WFTextTokenAttachment",
    }


def build_shortcut_plist(api_parse_url: str, mode: str = "full") -> bytes:
    """
    Build binary plist bytes for an iOS Shortcut that:
    - Accepts Share Sheet input (URL / Text / Safari Web Page) or falls back to Clipboard.
    - Sends POST JSON {"url": <Shortcut Input>} to TDLoader Studio.
    - Downloads every HD/4K video, photo album image, or Live Photo clip.
    - Saves all media directly into iPhone Photos (Recents / Gần đây).
    - Displays a completion notification.
    """
    uuid_text = str(uuid.uuid4()).upper()
    uuid_parse = str(uuid.uuid4()).upper()
    uuid_urls = str(uuid.uuid4()).upper()
    uuid_repeat_group = str(uuid.uuid4()).upper()
    uuid_dl_item = str(uuid.uuid4()).upper()
    uuid_save = str(uuid.uuid4()).upper()
    uuid_msg = str(uuid.uuid4()).upper()

    # Coerce any Share Sheet / Clipboard payload (URL, Rich Text, Chinese share text) to clean plain Text first
    coerce_text_action = {
        "WFWorkflowActionIdentifier": "is.workflow.actions.gettext",
        "WFWorkflowActionParameters": {
            "UUID": uuid_text,
            "WFTextActionText": _var_token_string({"Type": "ExtensionInput"}),
        },
    }

    json_body_items = [
        {
            "WFItemType": 0,
            "WFKey": _text_token_string("url"),
            "WFValue": _var_token_string(
                {
                    "OutputName": "Text",
                    "OutputUUID": uuid_text,
                    "Type": "ActionOutput",
                }
            ),
        }
    ]

    if mode == "direct":
        # Ultra-short shortcut for direct single video/photo download
        actions = [
            coerce_text_action,
            {
                "WFWorkflowActionIdentifier": "is.workflow.actions.downloadurl",
                "WFWorkflowActionParameters": {
                    "UUID": uuid_parse,
                    "WFHTTPBodyType": "JSON",
                    "WFHTTPMethod": "POST",
                    "WFJSONValues": {
                        "Value": {"WFDictionaryFieldValueItems": json_body_items},
                        "WFSerializationType": "WFDictionaryFieldValue",
                    },
                    "WFURL": _text_token_string(api_parse_url),
                },
            },
            {
                "WFWorkflowActionIdentifier": "is.workflow.actions.savetocameraroll",
                "WFWorkflowActionParameters": {
                    "UUID": uuid_save,
                    "WFInput": _action_output_attachment(uuid_parse, "Contents of URL"),
                },
            },
            {
                "WFWorkflowActionIdentifier": "is.workflow.actions.notification",
                "WFWorkflowActionParameters": {
                    "WFNotificationActionBody": "✅ Đã lưu video chất lượng gốc vào Thư viện ảnh!",
                    "WFNotificationActionTitle": "TDLoader Studio",
                },
            },
        ]
    else:
        # Full shortcut: supports Video HD/4K, Multi-Photo Albums, and Live Photos
        actions = [
            # 0. Convert any Share Sheet / Clipboard input (Douyin rich text / TikTok URL) to clean Text
            coerce_text_action,
            # 1. POST link/text to /api/ios/parse
            {
                "WFWorkflowActionIdentifier": "is.workflow.actions.downloadurl",
                "WFWorkflowActionParameters": {
                    "UUID": uuid_parse,
                    "WFHTTPBodyType": "JSON",
                    "WFHTTPMethod": "POST",
                    "WFJSONValues": {
                        "Value": {"WFDictionaryFieldValueItems": json_body_items},
                        "WFSerializationType": "WFDictionaryFieldValue",
                    },
                    "WFURL": _text_token_string(api_parse_url),
                },
            },
            # 2. Get "urls" list from JSON response
            {
                "WFWorkflowActionIdentifier": "is.workflow.actions.getvalueforkey",
                "WFWorkflowActionParameters": {
                    "UUID": uuid_urls,
                    "WFDictionaryKey": "urls",
                    "WFInput": _action_output_attachment(uuid_parse, "Contents of URL"),
                },
            },
            # 3. Repeat with Each URL in "urls"
            {
                "WFWorkflowActionIdentifier": "is.workflow.actions.repeat.each",
                "WFWorkflowActionParameters": {
                    "GroupingIdentifier": uuid_repeat_group,
                    "WFControlFlowMode": 0,
                    "WFInput": _action_output_attachment(uuid_urls, "Dictionary Value"),
                },
            },
            # 3a. Download media binary (lossless MP4 / crisp JPEG)
            {
                "WFWorkflowActionIdentifier": "is.workflow.actions.downloadurl",
                "WFWorkflowActionParameters": {
                    "UUID": uuid_dl_item,
                    "WFURL": _var_token_string(
                        {
                            "Type": "Variable",
                            "VariableName": "Repeat Item",
                        }
                    ),
                },
            },
            # 3b. Save directly to iPhone Photos (Recents / Gần đây)
            {
                "WFWorkflowActionIdentifier": "is.workflow.actions.savetocameraroll",
                "WFWorkflowActionParameters": {
                    "UUID": uuid_save,
                    "WFInput": _action_output_attachment(uuid_dl_item, "Contents of URL"),
                },
            },
            # 3c. End Repeat
            {
                "WFWorkflowActionIdentifier": "is.workflow.actions.repeat.each",
                "WFWorkflowActionParameters": {
                    "GroupingIdentifier": uuid_repeat_group,
                    "WFControlFlowMode": 2,
                },
            },
            # 4. Read status message from JSON response
            {
                "WFWorkflowActionIdentifier": "is.workflow.actions.getvalueforkey",
                "WFWorkflowActionParameters": {
                    "UUID": uuid_msg,
                    "WFDictionaryKey": "message",
                    "WFInput": _action_output_attachment(uuid_parse, "Contents of URL"),
                },
            },
            # 5. Show Notification on iPhone
            {
                "WFWorkflowActionIdentifier": "is.workflow.actions.notification",
                "WFWorkflowActionParameters": {
                    "WFNotificationActionBody": _var_token_string(
                        {
                            "OutputName": "Dictionary Value",
                            "OutputUUID": uuid_msg,
                            "Type": "ActionOutput",
                        }
                    ),
                    "WFNotificationActionTitle": "TDLoader Studio",
                },
            },
        ]

    shortcut_dict = {
        "WFWorkflowActions": actions,
        "WFWorkflowClientVersion": "2605.0.5",
        "WFWorkflowHasOutputFallback": False,
        "WFWorkflowHasShortcutInputVariables": True,
        "WFWorkflowIcon": {
            "WFWorkflowIconGlyphNumber": 59771,
            "WFWorkflowIconStartColor": 4282601983,  # Vibrant pink-magenta
        },
        "WFWorkflowImportQuestions": [],
        "WFWorkflowInputContentItemClasses": [
            "WFStringContentItem",
            "WFURLContentItem",
            "WFRichTextContentItem",
            "WFSafariWebPageContentItem",
            "WFArticleContentItem",
            "WFGenericFileContentItem",
        ],
        "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowMinimumClientVersionString": "900",
        "WFWorkflowNoInputBehavior": {
            "Name": "WFWorkflowNoInputBehaviorGetClipboard",
            "Parameters": {},
        },
        "WFWorkflowOutputContentItemClasses": [],
        "WFWorkflowTypes": [
            "NCWidget",
            "Watch",
            "ActionExtension",
        ],
    }

    return plistlib.dumps(shortcut_dict, fmt=plistlib.FMT_BINARY)


def generate_signed_shortcut(api_url: str, mode: str = "full", filename: str = "TDLoader Studio.shortcut") -> Tuple[bytes, bool]:
    """
    Generate and cryptographically sign the .shortcut file into Apple AEA1 format.
    Returns (shortcut_bytes, is_signed).
    """
    cache_key = (api_url, mode)
    cached = _SIGNED_CACHE.get(cache_key)
    if cached:
        return cached, True

    unsigned_bytes = build_shortcut_plist(api_url, mode=mode)

    for attempt in range(2):
        try:
            resp = requests.post(
                SIGN_API_URL,
                files={"file": (filename, unsigned_bytes, "application/octet-stream")},
                data={"mode": "anyone"},
                timeout=25,
            )
            if resp.status_code == 200 and resp.content.startswith(b"AEA1"):
                _SIGNED_CACHE[cache_key] = resp.content
                return resp.content, True
        except Exception as e:
            print(f"[Shortcut Sign Attempt {attempt + 1} Error] {e}")

    return unsigned_bytes, False
