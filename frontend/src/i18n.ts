// Every piece of UI text, in English and Hindi. Kept in one place so a missing translation is
// a type error, not a blank on screen.

export type Lang = "en" | "hi";

const en = {
  appTagline: "Scam checker",
  langSwitch: "हिंदी",
  langSwitchLabel: "हिंदी में देखें",
  bigText: "Bigger text",
  normalText: "Normal text",

  homeTitle: "How can we help?",
  homeCheckTitle: "Check something suspicious",
  homeCheckText: "A message, link, call, phone number or UPI ID.",
  homeCheckButton: "Check now",
  homeRecoverTitle: "Already lost money or shared an OTP?",
  homeRecoverText: "Get urgent steps and help with your complaint.",
  homeRecoverButton: "Get help now",

  checkTitle: "Is this a scam?",
  checkIntro: "Paste a message, link, phone number or UPI ID. Kavach checks it and tells you what to do.",
  inputLabel: "Message, link, number or UPI ID",
  inputPlaceholder: "Paste it here",
  addScreenshot: "Add screenshot",
  addRecording: "Add call recording",
  removeFile: "Remove",
  fileTooBig: "This file is too big. The limit is {mb} MB.",
  noteLabel: "Anything to add? (optional)",
  check: "Check it",
  continueRecovery: "Continue your recovery case",
  disclaimer:
    "Kavach helps you judge risk; it isn't the police or your bank. In an emergency call 1930.",
  emergencyBar: "Lost money? Call 1930 now",

  checking: "Checking…",
  stepReading: "Reading your file",
  stepChecking: "Checking links, numbers and UPI IDs",
  stepAdvisories: "Comparing with official warnings",
  stepVerdict: "Deciding",
  stepInvestigating: "Not sure yet, looking closer",
  lookedCloser: "Kavach looked closer.",
  stillWorking: "Still working. The free AI service is busy, so this can take up to a minute.",

  stampScam: "SCAM",
  stampSuspicious: "SUSPICIOUS",
  stampSafe: "LOOKS SAFE",
  stampUnsure: "NOT SURE",
  sureness: "How sure Kavach is: {pct}%",
  scamType: "Type: {type}",
  whatToDo: "What to do",
  whyTitle: "Why Kavach thinks so",
  officialSource: "Official source",
  checkedTitle: "What Kavach checked ({n})",
  checkFailed: "could not be checked",
  alreadyPaid: "I already paid or shared details",
  checkAnother: "Check something else",

  errorTitle: "That didn't work",
  tryAgain: "Try again",
  offline: "Can't reach Kavach. Check your internet connection and try again.",
  errBusy: "Kavach is busy right now because the free AI service has hit its limit. Please try again in a few minutes. If you've lost money, call 1930 now.",
  errTimeout: "This took too long. Please try again.",
  errTooMany: "You have checked a lot of messages in a short time. Please wait a few minutes and try again. If you've lost money, call 1930 now.",
  errAiDown: "The AI service isn't answering right now. Please try again in a minute.",

  recTitle: "Let's protect your money",
  recDoNow: "Do these now",
  call1930: "Call 1930",
  recDescribeLabel: "What happened? Write it in your own words.",
  recDescribePlaceholder: "For example: someone called saying they were from my bank, I shared the OTP and ₹5,000 was taken.",
  recMessageLabel: "The scam message, if you have it (optional)",
  recStart: "Continue",
  recAnswerLabel: "Your answer",
  send: "Send",
  skip: "Skip",
  finish: "That's all I know",
  recThinking: "Saving your answer…",
  reviewTitle: "Check your drafts",
  reviewIntro:
    "Kavach wrote these from your answers. Fill in every [add: …], fix anything wrong, then approve.",
  draftsEnglish: "The drafts are in English because banks and the complaint website use English.",
  gapsLeft: "{n} gaps left to fill",
  noGaps: "No gaps left",
  timeline: "What happened, in order",
  keyDetails: "Answers for the cybercrime.gov.in form",
  copy: "Copy",
  copied: "Copied",
  complaint: "Complaint for cybercrime.gov.in or the police",
  bankLetter: "Letter to your bank",
  approve: "Approve drafts",
  neverSubmits:
    "Kavach never sends anything for you. You submit the complaint and the letter yourself.",
  doneTitle: "Your evidence pack is ready",
  doneIntro:
    "Download it, then file the complaint at cybercrime.gov.in or call 1930, and send the letter to your bank.",
  downloadPdf: "Download evidence pack (PDF)",
  openPortal: "Open cybercrime.gov.in",
  editAgain: "Edit drafts again",
  deleteCase: "Delete my case",
  deleteConfirm: "Delete this case and everything you told Kavach? This can't be undone.",
  deleted: "Your case was deleted.",
  caseGone: "This case was not found. It may have expired after 30 days.",
  backHome: "Back to start",
} as const;

export type StringKey = keyof typeof en;

const hi: Record<StringKey, string> = {
  appTagline: "धोखाधड़ी जांच",
  langSwitch: "English",
  langSwitchLabel: "View in English",
  bigText: "बड़े अक्षर",
  normalText: "सामान्य अक्षर",

  homeTitle: "हम कैसे मदद करें?",
  homeCheckTitle: "किसी संदिग्ध चीज़ की जांच करें",
  homeCheckText: "मैसेज, लिंक, कॉल, फ़ोन नंबर या UPI ID।",
  homeCheckButton: "अभी जांचें",
  homeRecoverTitle: "पैसे जा चुके हैं या OTP बता दिया?",
  homeRecoverText: "तुरंत क्या करें जानें और शिकायत में मदद पाएं।",
  homeRecoverButton: "अभी मदद लें",

  checkTitle: "क्या यह धोखा है?",
  checkIntro: "मैसेज, लिंक, फ़ोन नंबर या UPI ID डालें। Kavach जांच करके बताएगा कि क्या करें।",
  inputLabel: "मैसेज, लिंक, नंबर या UPI ID",
  inputPlaceholder: "यहां पेस्ट करें",
  addScreenshot: "स्क्रीनशॉट जोड़ें",
  addRecording: "कॉल रिकॉर्डिंग जोड़ें",
  removeFile: "हटाएं",
  fileTooBig: "यह फ़ाइल बहुत बड़ी है। सीमा {mb} MB है।",
  noteLabel: "कुछ और बताना है? (ज़रूरी नहीं)",
  check: "जांचें",
  continueRecovery: "अपना रिकवरी केस जारी रखें",
  disclaimer:
    "Kavach जोखिम समझने में मदद करता है; यह पुलिस या आपका बैंक नहीं है। आपात स्थिति में 1930 पर कॉल करें।",
  emergencyBar: "पैसे गए? अभी 1930 पर कॉल करें",

  checking: "जांच हो रही है…",
  stepReading: "आपकी फ़ाइल पढ़ी जा रही है",
  stepChecking: "लिंक, नंबर और UPI ID की जांच",
  stepAdvisories: "सरकारी चेतावनियों से मिलान",
  stepVerdict: "फ़ैसला",
  stepInvestigating: "अभी पक्का नहीं, और जांच हो रही है",
  lookedCloser: "Kavach ने और गहराई से जांच की।",
  stillWorking: "अभी भी जांच चल रही है। मुफ़्त AI सेवा व्यस्त है, इसमें एक मिनट तक लग सकता है।",

  stampScam: "धोखा",
  stampSuspicious: "संदिग्ध",
  stampSafe: "सुरक्षित लगता है",
  stampUnsure: "पक्का नहीं",
  sureness: "Kavach कितना पक्का है: {pct}%",
  scamType: "प्रकार: {type}",
  whatToDo: "क्या करें",
  whyTitle: "Kavach ऐसा क्यों सोचता है",
  officialSource: "आधिकारिक स्रोत",
  checkedTitle: "Kavach ने क्या जांचा ({n})",
  checkFailed: "जांच नहीं हो पाई",
  alreadyPaid: "मैंने पैसे दे दिए या जानकारी बता दी",
  checkAnother: "कुछ और जांचें",

  errorTitle: "यह नहीं हो पाया",
  tryAgain: "फिर से कोशिश करें",
  offline: "Kavach तक नहीं पहुंच पा रहे। इंटरनेट कनेक्शन जांचें और फिर से कोशिश करें।",
  errBusy: "मुफ़्त AI सेवा की सीमा पूरी होने से Kavach अभी व्यस्त है। कुछ मिनट बाद फिर कोशिश करें। अगर पैसे गए हैं, तो अभी 1930 पर कॉल करें।",
  errTimeout: "इसमें बहुत समय लग गया। फिर से कोशिश करें।",
  errTooMany: "आपने कम समय में बहुत सारे मैसेज जांचे हैं। कुछ मिनट रुककर फिर कोशिश करें। अगर पैसे गए हैं, तो अभी 1930 पर कॉल करें।",
  errAiDown: "AI सेवा अभी जवाब नहीं दे रही। एक मिनट बाद फिर कोशिश करें।",

  recTitle: "आइए आपके पैसे बचाएं",
  recDoNow: "ये काम अभी करें",
  call1930: "1930 पर कॉल करें",
  recDescribeLabel: "क्या हुआ? अपने शब्दों में लिखें।",
  recDescribePlaceholder:
    "जैसे: किसी ने बैंक से होने का दावा करके कॉल किया, मैंने OTP बता दिया और ₹5,000 कट गए।",
  recMessageLabel: "धोखे वाला मैसेज, अगर आपके पास है (ज़रूरी नहीं)",
  recStart: "आगे बढ़ें",
  recAnswerLabel: "आपका जवाब",
  send: "भेजें",
  skip: "छोड़ें",
  finish: "मुझे बस इतना पता है",
  recThinking: "आपका जवाब सहेजा जा रहा है…",
  reviewTitle: "अपने ड्राफ़्ट जांचें",
  reviewIntro:
    "Kavach ने आपके जवाबों से ये लिखे हैं। हर [add: …] भरें, जो गलत हो उसे ठीक करें, फिर मंज़ूर करें।",
  draftsEnglish: "ड्राफ़्ट अंग्रेज़ी में हैं, क्योंकि बैंक और शिकायत वेबसाइट अंग्रेज़ी में लेते हैं।",
  gapsLeft: "{n} जगह भरनी बाकी",
  noGaps: "सब भर गया",
  timeline: "क्या हुआ, क्रम से",
  keyDetails: "cybercrime.gov.in फ़ॉर्म के लिए जवाब",
  copy: "कॉपी करें",
  copied: "कॉपी हो गया",
  complaint: "cybercrime.gov.in या पुलिस के लिए शिकायत",
  bankLetter: "आपके बैंक के लिए पत्र",
  approve: "ड्राफ़्ट मंज़ूर करें",
  neverSubmits: "Kavach आपकी ओर से कुछ नहीं भेजता। शिकायत और पत्र आप खुद जमा करते हैं।",
  doneTitle: "आपका सबूत पैक तैयार है",
  doneIntro:
    "इसे डाउनलोड करें, फिर cybercrime.gov.in पर शिकायत करें या 1930 पर कॉल करें, और पत्र अपने बैंक को भेजें।",
  downloadPdf: "सबूत पैक डाउनलोड करें (PDF)",
  openPortal: "cybercrime.gov.in खोलें",
  editAgain: "ड्राफ़्ट फिर से बदलें",
  deleteCase: "मेरा केस मिटाएं",
  deleteConfirm: "यह केस और Kavach को बताई हर बात मिटा दें? यह वापस नहीं होगा।",
  deleted: "आपका केस मिटा दिया गया।",
  caseGone: "यह केस नहीं मिला। 30 दिन बाद केस अपने-आप मिट जाते हैं।",
  backHome: "शुरुआत पर जाएं",
};

const STRINGS: Record<Lang, Record<StringKey, string>> = { en, hi };

export function translate(lang: Lang, key: StringKey, vars?: Record<string, string | number>) {
  let s = STRINGS[lang][key];
  for (const [k, v] of Object.entries(vars ?? {})) s = s.replace(`{${k}}`, String(v));
  return s;
}

export const SCAM_TYPES: Record<string, Record<Lang, string>> = {
  fake_kyc: { en: "Fake KYC update", hi: "फ़र्ज़ी KYC अपडेट" },
  digital_arrest: { en: "Digital arrest", hi: "डिजिटल अरेस्ट" },
  task_job: { en: "Task / part-time job scam", hi: "टास्क / पार्ट-टाइम जॉब ठगी" },
  fake_courier: { en: "Fake courier or parcel", hi: "फ़र्ज़ी कूरियर या पार्सल" },
  upi_refund: { en: "UPI refund or collect request", hi: "UPI रिफ़ंड या कलेक्ट रिक्वेस्ट" },
  investment: { en: "Investment or trading scam", hi: "निवेश या ट्रेडिंग ठगी" },
  lottery: { en: "Lottery or prize", hi: "लॉटरी या इनाम" },
  electricity_bill: { en: "Electricity bill threat", hi: "बिजली बिल कटने की धमकी" },
  sextortion: { en: "Sextortion or blackmail", hi: "सेक्सटॉर्शन या ब्लैकमेल" },
  loan_app: { en: "Loan app harassment", hi: "लोन ऐप उत्पीड़न" },
  fake_customer_care: { en: "Fake customer care", hi: "फ़र्ज़ी कस्टमर केयर" },
  other: { en: "Other fraud", hi: "अन्य धोखाधड़ी" },
};

// What each check is called on screen (backend tool names).
export const CHECK_NAMES: Record<string, Record<Lang, string>> = {
  detect_pressure_tactics: { en: "Pressure tricks in the message", hi: "मैसेज में दबाव की चालें" },
  detect_prompt_injection: { en: "Tricks aimed at AI checkers", hi: "AI जांच को धोखा देने की चाल" },
  check_lookalike_domain: { en: "Fake-looking website name", hi: "नकली दिखने वाली वेबसाइट" },
  get_domain_age: { en: "How old the website is", hi: "वेबसाइट कितनी पुरानी है" },
  expand_short_url: { en: "Where the short link leads", hi: "छोटा लिंक कहां ले जाता है" },
  check_url_reputation: { en: "Lists of known scam websites", hi: "धोखाधड़ी वाली साइटों की सूचियां" },
  check_upi_handle: { en: "UPI ID", hi: "UPI ID" },
  check_phone_number: { en: "Phone number", hi: "फ़ोन नंबर" },
  search_scam_patterns: { en: "Official warnings", hi: "सरकारी चेतावनियां" },
  inspect_link: { en: "What the linked page asks for", hi: "लिंक वाला पेज क्या मांगता है" },
  read_screenshot: { en: "Reading the screenshot", hi: "स्क्रीनशॉट पढ़ना" },
  transcribe_audio: { en: "Listening to the recording", hi: "रिकॉर्डिंग सुनना" },
};

export function checkName(tool: string, lang: Lang) {
  return CHECK_NAMES[tool]?.[lang] ?? tool;
}

export function scamTypeName(type: string, lang: Lang) {
  return SCAM_TYPES[type]?.[lang] ?? type;
}
