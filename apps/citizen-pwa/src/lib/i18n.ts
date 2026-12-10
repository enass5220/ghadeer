/** English and Arabic strings for the driver app. Arabic switches the page to right-to-left. */

const EN = {
  // map and buttons
  mapLabel: 'Flood hazard map',
  close: 'Close',
  reportButton: 'Report Flood',
  muteAudio: 'Mute audio warnings',
  unmuteAudio: 'Unmute audio warnings',
  audioOn: 'Audio warnings on.',
  pastFlood: 'Past flood spots',
  pastShow: 'Show past flood spots',
  pastHide: 'Hide past flood spots',
  pastShown: 'Showing past flood spots (teal rings).',
  pastHidden: 'Past flood spots hidden.',
  centre: 'Centre on my location',
  language: 'Language',
  otherLanguage: 'عربي',
  notifyLabel: 'Flood alert notifications',
  notifyOn: 'Confirmed floods will also come as notifications.',
  notifyOff: 'Notifications off. Alerts still pop up in the app.',
  notifyBlocked: 'Notifications are blocked. Allow them in your browser settings.',
  notifyUnsupported: 'This browser cannot show notifications.',
  colorsLabel: 'Colors shown on the map',
  colorYellow: 'Shallow / low risk',
  colorOrange: 'Deep / medium risk',
  colorRed: 'Impassable / high risk',
  colorPurple: 'Unconfirmed (traffic, AI)',
  gpsNone: 'This device has no GPS access',
  gpsOff: 'Location is off: allow it for hazard warnings',
  gpsWaiting: 'Waiting for GPS…',

  // toasts
  reportThanks: 'Thanks! Your report is live for other drivers.',
  reportThanksOn: 'Thanks! Your report on {road} is live for other drivers.',
  reportFailed: 'Report failed. Please try again.',
  offlineRetry: 'You are offline. Try again when you have signal.',
  thanksConfirm: 'Thanks for confirming.',
  thanksOffMap: 'Thanks. The spot is off the map, and remembered as a flood spot for future storms.',
  thanksNoted: 'Thanks, noted. It leaves the map once others say so too.',
  thanksAi: 'Thanks. Your answer helps the AI learn.',
  sendFailed: 'Could not send. Check your connection.',

  // top banner
  offline: 'Offline · using hazards saved {time}',
  checking: 'Checking conditions…',
  rainNoReports: '🌧 Raining now · no flooded roads reported yet',
  rainShown: '🌧 Raining now · flood-prone roads shown',
  rainComingOne: 'Rain on the way · possible flooding on 1 road',
  rainComing: 'Rain on the way · possible flooding on {n} roads',
  noRainNone: 'No rain · no flooded roads reported right now',
  noRain: 'No rain right now',

  // severity and sources
  sev1: 'Shallow / Splashing',
  sev2: 'Curb-High / Deep',
  sev3: 'Impassable / Stalled Cars',
  sev1Advice: 'Pass slowly',
  sev2Advice: 'Sedans at risk',
  sev3Advice: 'Turn around',
  sev1Spoken: 'Shallow',
  sev2Spoken: 'Deep',
  sev3Spoken: 'Impassable',
  srcCrowd: 'Crowd',
  srcTraffic: 'Traffic Anomaly',
  srcAi: 'AI Forecast',
  srcBasin: 'Chronic Basin',
  srcMawasim: 'Mawasim',

  // report drawer
  stillFloodedQ: 'Is it still flooded here?',
  unconfirmedTitle: 'Unconfirmed: possible flooding',
  unconfirmedHint: 'Tell us what you see',
  source: 'Source',
  confidence: 'Confidence',
  stillThere: 'Still there',
  lastSeen: 'Last seen',
  unsafe: 'Not safe for a sedan.',
  safe: 'A sedan should pass with care.',
  minAgo: '{n} min ago',
  hAgo: '{n} h ago',
  dAgo: '{n} d ago',
  btnStillFlooded: 'Still flooded',
  btnFlooded: 'Flooded',
  btnWaterGone: 'Water gone',
  btnDryNow: 'Dry now',
  btnNeverFlooded: 'Never flooded',
  btnWrongAlert: 'Wrong alert',
  stillLikely: 'Likely still flooded.',
  stillProbably: 'Probably still flooded: nobody has confirmed it lately.',
  stillOld: 'Not confirmed for days. Water here rarely drains, so it stays on the map until someone says it is gone.',
  stillThereBadge: 'Still there: {pct}%',

  // segment and AI drawers
  possibleFlooding: 'Possible flooding',
  floodProneRoad: 'Flood-prone road',
  aroundTime: ' around {time}',
  forecastText:
    'Possible flooding{at}: the AI expects this road to flood in the coming rain. Nobody has confirmed water here yet.',
  aiForecastPct: 'AI forecast {n}%',
  aiRiskPct: 'AI risk {n}%',
  basinScore: 'Basin score {n}',
  planRoute: 'Plan another route if you can. If you pass it and see water, report it.',
  basinText: 'Chronic Basin: this road dips and floods in heavy rain.',
  knownText: 'Known flood spot: this road has flooded before, and water here is slow to drain.',
  aiText: 'AI Forecast: high flood risk during this rain.',
  avoid: 'Avoid if you can, or drive through only if you can see the road.',
  aiRiskTitle: 'AI flood risk',
  aiConfirmedText: 'Flooding confirmed: people reported water where the AI predicted it.',
  aiPredictedText: 'The AI expects this road may flood{at}. Nobody has confirmed water here yet.',
  forecast24: 'Forecast (24 h)',
  riskNow: 'Risk now',
  passedHere: 'Passed here? Tell us what you saw.',

  // report sheet
  reportTitle: 'Report a flood',
  usingGps: 'Using your GPS location.',
  noGps: 'No GPS fix: placed at the map centre.',
  onAiRoad: 'Placed on the road the AI flagged.',
  dragPin: 'Tap anywhere on the map to move the red pin, as far away as you like, or drag it. Tip: long-press the map to report any spot.',
  atYou: 'At your location.',
  fromYou: '{d} from you.',
  unitM: 'm',
  unitKm: 'km',
  streetLoading: 'Finding the street name…',
  streetUnknown: 'Street name unknown',
  optShallow: 'Shallow',
  optShallowHint: 'Splashing · pass slowly',
  optDeep: 'Deep / Sedan Risk',
  optDeepHint: 'Curb-high water',
  optImpassable: 'Impassable',
  optImpassableHint: 'Stalled cars · turn around',

  // spoken and confirmed alerts
  onRoad: ' on {road}',
  warnReport: 'Warning: {kind} flood hazard reported {d} meters ahead. Use caution or reroute.',
  warnForecast: 'Caution: possible flooding forecast{road} {d} meters ahead.',
  warnRoad: 'Warning: flood-prone road{road} {d} meters ahead. Use caution or reroute.',
  confirmedTitle: 'Flooding confirmed',
  confirmedBody: 'People confirmed flooding the AI predicted{road}. Avoid it if you can.',
  showOnMap: 'Show on map',
  ok: 'OK',
}

export type StringKey = keyof typeof EN

const AR: Record<StringKey, string> = {
  mapLabel: 'خريطة مخاطر الغرق',
  close: 'إغلاق',
  reportButton: 'بلّغ عن غرق',
  muteAudio: 'كتم التنبيهات الصوتية',
  unmuteAudio: 'تشغيل التنبيهات الصوتية',
  audioOn: 'تم تشغيل التنبيهات الصوتية.',
  pastFlood: 'مواقع غرق سابقة',
  pastShow: 'إظهار مواقع الغرق السابقة',
  pastHide: 'إخفاء مواقع الغرق السابقة',
  pastShown: 'عرض مواقع الغرق السابقة (حلقات فيروزية).',
  pastHidden: 'تم إخفاء مواقع الغرق السابقة.',
  centre: 'التوسيط على موقعي',
  language: 'اللغة',
  otherLanguage: 'EN',
  notifyLabel: 'إشعارات تنبيه الغرق',
  notifyOn: 'ستصلك حالات الغرق المؤكدة كإشعارات أيضًا.',
  notifyOff: 'الإشعارات متوقفة. ستظهر التنبيهات داخل التطبيق.',
  notifyBlocked: 'الإشعارات محظورة. اسمح بها من إعدادات المتصفح.',
  notifyUnsupported: 'هذا المتصفح لا يدعم الإشعارات.',
  colorsLabel: 'الألوان الظاهرة على الخريطة',
  colorYellow: 'ضحل / خطر منخفض',
  colorOrange: 'عميق / خطر متوسط',
  colorRed: 'غير سالك / خطر مرتفع',
  colorPurple: 'غير مؤكد (حركة المرور، الذكاء الاصطناعي)',
  gpsNone: 'هذا الجهاز لا يملك وصولًا إلى GPS',
  gpsOff: 'الموقع متوقف: فعّله لتصلك تحذيرات المخاطر',
  gpsWaiting: 'بانتظار إشارة GPS…',

  reportThanks: 'شكرًا! بلاغك ظاهر الآن للسائقين الآخرين.',
  reportThanksOn: 'شكرًا! بلاغك عن {road} ظاهر الآن للسائقين الآخرين.',
  reportFailed: 'تعذّر إرسال البلاغ. حاول مرة أخرى.',
  offlineRetry: 'أنت غير متصل. حاول مرة أخرى عند توفر الإشارة.',
  thanksConfirm: 'شكرًا على التأكيد.',
  thanksOffMap: 'شكرًا. أُزيلت النقطة من الخريطة، وستبقى محفوظة كموقع غرق للعواصف القادمة.',
  thanksNoted: 'شكرًا، تم التسجيل. ستُزال من الخريطة عندما يؤكد آخرون ذلك.',
  thanksAi: 'شكرًا. إجابتك تساعد الذكاء الاصطناعي على التعلّم.',
  sendFailed: 'تعذّر الإرسال. تحقق من الاتصال.',

  offline: 'غير متصل · نعرض المخاطر المحفوظة الساعة {time}',
  checking: 'جارٍ التحقق من الأحوال…',
  rainNoReports: '🌧 تمطر الآن · لا توجد طرق غارقة مبلّغ عنها بعد',
  rainShown: '🌧 تمطر الآن · تظهر الطرق المعرّضة للغرق',
  rainComingOne: 'أمطار قادمة · احتمال غرق في طريق واحد',
  rainComing: 'أمطار قادمة · احتمال غرق في {n} طرق',
  noRainNone: 'لا أمطار · لا توجد طرق غارقة مبلّغ عنها حاليًا',
  noRain: 'لا أمطار حاليًا',

  sev1: 'ضحل / رذاذ',
  sev2: 'بارتفاع الرصيف / عميق',
  sev3: 'غير سالك / سيارات متعطلة',
  sev1Advice: 'مرّ ببطء',
  sev2Advice: 'خطر على السيارات الصالون',
  sev3Advice: 'استدر وارجع',
  sev1Spoken: 'ضحل',
  sev2Spoken: 'عميق',
  sev3Spoken: 'غير سالك',
  srcCrowd: 'بلاغ مواطن',
  srcTraffic: 'خلل في حركة المرور',
  srcAi: 'توقع الذكاء الاصطناعي',
  srcBasin: 'منخفض مزمن',
  srcMawasim: 'مواسم',

  stillFloodedQ: 'هل ما زال المكان غارقًا؟',
  unconfirmedTitle: 'غير مؤكد: احتمال غرق',
  unconfirmedHint: 'أخبرنا بما تراه',
  source: 'المصدر',
  confidence: 'الثقة',
  stillThere: 'ما زال موجودًا',
  lastSeen: 'آخر مشاهدة',
  unsafe: 'غير آمن لسيارة صالون.',
  safe: 'يمكن لسيارة صالون المرور بحذر.',
  minAgo: 'منذ {n} دقيقة',
  hAgo: 'منذ {n} ساعة',
  dAgo: 'منذ {n} يوم',
  btnStillFlooded: 'ما زال غارقًا',
  btnFlooded: 'غارق',
  btnWaterGone: 'انحسرت المياه',
  btnDryNow: 'جاف الآن',
  btnNeverFlooded: 'لم يكن غارقًا',
  btnWrongAlert: 'تنبيه خاطئ',
  stillLikely: 'على الأرجح ما زال غارقًا.',
  stillProbably: 'ربما ما زال غارقًا: لم يؤكده أحد مؤخرًا.',
  stillOld: 'لم يُؤكَّد منذ أيام. المياه هنا نادرًا ما تنصرف، لذا يبقى على الخريطة حتى يقول أحد إنها انحسرت.',
  stillThereBadge: 'ما زال موجودًا: {pct}%',

  possibleFlooding: 'احتمال غرق',
  floodProneRoad: 'طريق معرّض للغرق',
  aroundTime: ' حوالي الساعة {time}',
  forecastText: 'احتمال غرق{at}: يتوقع الذكاء الاصطناعي أن يغرق هذا الطريق في الأمطار القادمة. لم يؤكد أحد وجود مياه هنا بعد.',
  aiForecastPct: 'توقع الذكاء الاصطناعي {n}%',
  aiRiskPct: 'خطر الذكاء الاصطناعي {n}%',
  basinScore: 'مؤشر المنخفض {n}',
  planRoute: 'خطط لطريق آخر إن أمكن. وإذا مررت به ورأيت مياهًا، بلّغ عنها.',
  basinText: 'منخفض مزمن: هذا الطريق منخفض ويغرق في الأمطار الغزيرة.',
  knownText: 'موقع غرق معروف: غرق هذا الطريق من قبل، والمياه هنا بطيئة التصريف.',
  aiText: 'توقع الذكاء الاصطناعي: خطر غرق مرتفع خلال هذه الأمطار.',
  avoid: 'تجنّبه إن أمكن، أو اعبره فقط إذا كنت ترى الطريق.',
  aiRiskTitle: 'خطر غرق متوقع',
  aiConfirmedText: 'غرق مؤكد: أبلغ أشخاص عن مياه حيث توقّعها الذكاء الاصطناعي.',
  aiPredictedText: 'يتوقع الذكاء الاصطناعي أن هذا الطريق قد يغرق{at}. لم يؤكد أحد وجود مياه هنا بعد.',
  forecast24: 'التوقع (24 ساعة)',
  riskNow: 'الخطر الآن',
  passedHere: 'مررت من هنا؟ أخبرنا بما رأيت.',

  reportTitle: 'بلّغ عن غرق',
  usingGps: 'نستخدم موقعك من GPS.',
  noGps: 'لا يوجد موقع GPS: وُضع الدبوس في وسط الخريطة.',
  onAiRoad: 'وُضع على الطريق الذي نبّه إليه الذكاء الاصطناعي.',
  dragPin: 'المس أي مكان على الخريطة لنقل الدبوس الأحمر مهما كان بعيدًا، أو اسحبه. نصيحة: اضغط مطولًا على الخريطة للتبليغ عن أي مكان.',
  atYou: 'في موقعك.',
  fromYou: 'على بُعد {d} منك.',
  unitM: 'م',
  unitKm: 'كم',
  streetLoading: 'جارٍ البحث عن اسم الشارع…',
  streetUnknown: 'اسم الشارع غير معروف',
  optShallow: 'ضحل',
  optShallowHint: 'رذاذ · مرّ ببطء',
  optDeep: 'عميق / خطر على الصالون',
  optDeepHint: 'مياه بارتفاع الرصيف',
  optImpassable: 'غير سالك',
  optImpassableHint: 'سيارات متعطلة · استدر وارجع',

  onRoad: ' في {road}',
  warnReport: 'تحذير: خطر غرق {kind} على بعد {d} متر أمامك. توخَّ الحذر أو غيّر طريقك.',
  warnForecast: 'تنبيه: احتمال غرق متوقع{road} على بعد {d} متر أمامك.',
  warnRoad: 'تحذير: طريق معرّض للغرق{road} على بعد {d} متر أمامك. توخَّ الحذر أو غيّر طريقك.',
  confirmedTitle: 'غرق مؤكد',
  confirmedBody: 'أكد أشخاص غرقًا توقّعه الذكاء الاصطناعي{road}. تجنّبه إن أمكن.',
  showOnMap: 'اعرض على الخريطة',
  ok: 'حسنًا',
}

export type Lang = 'en' | 'ar'
const LANG_KEY = 'fg.lang'

function initialLang(): Lang {
  if (typeof window === 'undefined') return 'en'
  const saved = localStorage.getItem(LANG_KEY)
  if (saved === 'en' || saved === 'ar') return saved
  return navigator.language?.toLowerCase().startsWith('ar') ? 'ar' : 'en'
}

let lang: Lang = initialLang()

function applyToDocument(): void {
  if (typeof document === 'undefined') return
  document.documentElement.lang = lang
  document.documentElement.dir = lang === 'ar' ? 'rtl' : 'ltr'
}
applyToDocument()

export const getLang = (): Lang => lang

export function setLang(next: Lang): void {
  lang = next
  localStorage.setItem(LANG_KEY, next)
  applyToDocument()
}

/** Locale for dates and times (Libyan Arabic keeps Latin digits). */
export const locale = () => (lang === 'ar' ? 'ar-LY' : 'en')

export function t(key: StringKey, vars: Record<string, string | number> = {}): string {
  return (lang === 'ar' ? AR : EN)[key].replace(/\{(\w+)\}/g, (_, k: string) => String(vars[k] ?? ''))
}
