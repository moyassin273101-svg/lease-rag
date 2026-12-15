"""Word lists for synthetic lease contracts (development and tests only).

Every name here is invented for test data: given names are common words combined with invented
family names, and companies carry the word "example" or "test". No entry describes a real person
or organization (CLAUDE.md rule 15).
"""

from typing import Final

GIVEN_NAMES: Final = (
    "سالم",
    "فهد",
    "خالد",
    "ماجد",
    "نواف",
    "بدر",
    "هيثم",
    "ريم",
    "نورة",
    "سارة",
    "هند",
    "لمى",
)
FAMILY_NAMES: Final = (
    "المثالي",
    "التجريبي",
    "الافتراضي",
    "النموذجي",
    "الاختباري",
    "الوهمي",
)
COMPANIES: Final = (
    "شركة المثال للعقارات",
    "مؤسسة الاختبار للاستثمار",
    "شركة النموذج للتطوير",
)
DISTRICTS: Final = ("حي النموذج", "حي المثال", "حي التجربة", "حي الاختبار")
UNIT_KINDS: Final = ("شقة", "مكتب", "محل")

TITLE: Final = "عقد إيجار"
CONTRACT_NUMBER_LABEL: Final = "رقم العقد"
PREVIOUS_CONTRACT_LABEL: Final = "تجديد للعقد رقم"
LESSOR_LABEL: Final = "الطرف الأول (المؤجر)"
LESSEE_LABEL: Final = "الطرف الثاني (المستأجر)"
LESSOR_ADDRESS_LABEL: Final = "عنوان المؤجر"
PROPERTY_LOCATION_LABEL: Final = "موقع العقار"
CITY_WORD: Final = "مدينة"
UNIT_LABEL: Final = "رقم الوحدة"
START_LABEL: Final = "تاريخ بداية العقد"
END_LABEL: Final = "تاريخ نهاية العقد"
RENT_LABEL: Final = "قيمة الإيجار السنوية"
RIYAL: Final = "ريال"
HIJRI_MARK: Final = "هـ"
GREGORIAN_MARK: Final = "م"
SIGNATURES: Final = "التوقيعات"

# Clause headings: "the clause" + ordinal, then the clause title.
CLAUSE_WORD: Final = "البند"
ORDINALS: Final = (
    "الأول",
    "الثاني",
    "الثالث",
    "الرابع",
    "الخامس",
    "السادس",
    "السابع",
    "الثامن",
)
CLAUSES: Final = (
    ("مدة العقد", "تبدأ مدة هذا العقد من التاريخ المذكور وتنتهي في تاريخ نهاية العقد."),
    ("قيمة الإيجار", "يلتزم المستأجر بدفع قيمة الإيجار السنوية على دفعتين متساويتين."),
    ("التأمين", "يدفع المستأجر مبلغ تأمين يعاد إليه عند انتهاء العقد وتسليم الوحدة."),
    ("الصيانة", "يتحمل المؤجر الصيانة الأساسية ويتحمل المستأجر الصيانة الدورية للوحدة."),
    ("استخدام الوحدة", "يستخدم المستأجر الوحدة للغرض المتفق عليه ولا يجوز تغييره."),
    ("التجديد", "يجدد العقد بموافقة الطرفين كتابة قبل نهاية المدة بثلاثين يوما."),
    ("الإخلاء", "يلتزم المستأجر بإخلاء الوحدة وتسليمها بحالة جيدة عند نهاية العقد."),
    ("النزاعات", "تحل النزاعات وديا وإلا فتختص بها الجهة القضائية المختصة."),
)
