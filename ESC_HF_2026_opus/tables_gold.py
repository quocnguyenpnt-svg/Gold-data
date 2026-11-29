"""Hand-labelled parts of the ESC 2026 heart failure gold (Opus): tables without Class/Level cells,
the figures that are tables drawn as graphics, the figure route classes, and the flowchart anchors
of figures whose labels are images.

Every Recommendation Table, Table 5 (new recommendations) and Table 6 (revised recommendations) is
extracted by rule in build_reference.py from their Class/Level cells. The tables below have no such
cells, so they are copied by hand from the text layer and checked against renders of pp. 8, 9, 11,
22, 24, 25, 36, 37, 44, 52, 53, 57, 58, 59, 63 and 75.

Conventions (same as the rule-based tables):
- a cell carrying a superscript (citation, footnote letter, or the 2 of m2) is not scored (None):
  its Markdown rendering varies;
- a header that is a merged or blank cell is None;
- row labels are the first cell, or its opening words when the cell is long; list numbers and
  bullets are left out;
- multi-line cells are written with single spaces; the scorer drops whitespace anyway;
- ligatures in the text layer (fi, ff) are written as plain letters; the scorer applies NFKC.
"""


def T(id, page, label, headers, rows, kind="table", continues=None):
    return dict(id=id, source_page=page, label=label, column_headers=headers,
                rows=[dict(label=r[0], values=list(r[1:])) for r in rows], kind=kind,
                continues=continues)


def L(*labels):
    """Rows scored by label only (one-column tables and list columns)."""
    return [(x,) for x in labels]


HAND_TABLES = [
    T("t1-p8", 8, "Table 1 Classes of recommendations",
      ["Class of recommendation", "Definition", "Wording to use"],
      [("I", "Evidence and/or general agreement that a given treatment or procedure is beneficial, useful, "
             "effective.", "“is recommended” or “is indicated”"),
       ("II", "Conflicting evidence and/or a divergence of opinion about the usefulness/efficacy of the given "
              "treatment or procedure.", None),
       ("IIa", "Weight of evidence/opinion is in favour of usefulness/efficacy.", "“should be considered”"),
       ("IIb", "Usefulness/efficacy is less well established by evidence/opinion.", "“may be considered”"),
       ("III", "Evidence or general agreement that the given treatment or procedure is not useful/effective, "
               "and in some cases may be harmful.", "“is not recommended”")]),
    # A, B1 and B2 carry footnote letters
    T("t2-p9", 9, "Table 2 Levels of evidence—therapy and prevention",
      ["Level of evidence", "Definition"],
      [("A", None), ("B1", None), ("B2", None),
       ("C", "Preliminary evidence from non-randomized studies without careful control of major sources of "
             "bias, a single small, underpowered randomized controlled trial, or expert consensus.")]),
    T("t3-p9", 9, "Table 3 Levels of evidence—diagnostic tests and prediction models",
      ["Level of evidence", "Diagnostic test", "Prediction model (including diagnostic and prognostic models)"],
      [("A", "Conclusive evidence of adequate diagnostic ability from at least two high-quality studies",
        "Conclusive evidence of adequate predictive ability from at least one high-quality derivation study, "
        "and two or more external validation studies of at least moderate quality."),
       ("B", "Suggestive evidence of adequate diagnostic ability from a single high-quality or at least two "
             "moderate-quality studies.",
        "Suggestive evidence of adequate predictive ability from one or more derivation and one or more "
        "external validation studies of at least moderate quality."),
       ("C", "Preliminary evidence of adequate diagnostic ability from a single moderate-quality study, any "
             "number of low-quality studies, or expert consensus.",
        "Preliminary evidence of adequate predictive ability from a derivation study of at least moderate "
        "quality, but with external validation absent or in a low-quality study, or a derivation study of "
        "low quality (irrespective of external validation).")]),
    # one-column table: header and rows scored by label only
    T("t4-p11", 11, "Table 4 New concepts", ["New concepts"],
      L("HFrEF has been expanded to include LVEF up to 50%", "HFmrEF has been removed",
        "HFpEF includes LVEF from 50% and above", "Decompensated HF replaces acute HF",
        "Stages of HF (A–D) ranging from risk factors to advanced HF have been adopted",
        "New classifications for medical and interventional therapy have been introduced")),
    # Two side-by-side lists, aligned line by line. Signs with an empty Symptoms cell
    # (Cheyne–Stokes respiration … Narrow pulse pressure) cannot be keyed and are not scored.
    T("t7-p22", 22, "Table 7 Symptoms and signs of heart failure", ["Symptoms", "Signs"],
      [("Typical", "More specific"),
       ("Dyspnoea", "Elevated jugular venous pressure"),
       ("Orthopnoea", "Hepatojugular reflux"),
       ("Paroxysmal nocturnal dyspnoea", "Third heart sound (gallop rhythm)"),
       ("Reduced exercise tolerance", "Laterally displaced apical impulse"),
       ("Fatigue, tiredness, increased time to recover after exercise", None),
       ("Ankle oedema", None),
       ("Less typical", "Less specific"),
       ("Nocturnal cough", "Weight gain (>2 kg/week)"),
       ("Wheezing", "Weight loss (in advanced HF)"),
       ("Bloated feeling", "Tissue wasting (cachexia)"),
       ("Loss of appetite", "Cardiac murmur"),
       ("Confusion (especially in the", "Peripheral oedema (ankle, sacral, scrotal)"),
       ("Depression", "Pulmonary crepitations"),
       ("Palpitations", "Pleural effusion"),
       ("Dizziness", "Tachycardia"),
       ("Syncope", "Irregular pulse"),
       ("Bendopnoea", "Tachypnoea")]),
    T("t8-p22", 22, "Table 8 New York Heart Association functional classification based on severity of "
                    "symptoms and physical activity",
      ["NYHA class", "Severity of symptoms and physical activity"],
      [("Class I", "No limitation of physical activity. Ordinary physical activity does not cause undue "
                   "breathlessness, fatigue, or palpitations."),
       ("Class II", "Slight limitation of physical activity. Comfortable at rest, but ordinary physical "
                    "activity results in undue breathlessness, fatigue, or palpitations."),
       ("Class III", "Marked limitation of physical activity. Comfortable at rest, but less than ordinary "
                     "activity results in undue breathlessness, fatigue, or palpitations."),
       ("Class IV", "Unable to carry on any physical activity without discomfort. Symptoms at rest can be "
                    "present. If any physical activity is undertaken, discomfort is increased.")]),
    # 'ARNI^b/ACE-I/ARB' is left out: its opening word carries the superscript
    T("t9-p24", 24, "Table 9 Causes for increase or decrease in natriuretic peptide levels",
      ["Causes for increased natriuretic peptide levels"],
      L("Acute coronary syndrome", "Advanced age", "Atrial fibrillation", "Cardiac contusion", "COPD",
        "Critical illness", "Female sex", "Kidney dysfunction", "LV hypertrophy", "Myocarditis",
        "Obstructive sleep apnoea", "Paraneoplastic syndrome", "Pulmonary embolism",
        "Pulmonary hypertension", "RV pacing", "Severe anaemia", "Severe endocrine dysfunction",
        "Severe infections (including pneumonia and sepsis)", "Severe liver disease",
        "Severe metabolic acidosis and diabetic ketoacidosis", "Subarachnoid haemorrhage",
        "Systemic hypertension", "Valvular heart disease",
        "Causes for decreased natriuretic peptide levels", "African ancestry", "Beta-blockers",
        "Constrictive pericarditis", "MRA", "Obesity", "SGLT2-I")),
    T("t10-p25", 25, "Table 10 Simplified echocardiographic criteria for supporting objective evidence of "
                     "heart failure with preserved ejection fraction",
      ["Criteria", "Echocardiographic threshold"],
      [("LV hypertrophy", None),                        # g/m^2
       ("LA dilatation (volume indexed by BSA)", None),  # mL/m^2
       ("Increased likelihood of elevated LV filling pressure", None),  # E/e′ >9 at rest^a
       ("Raised estimated systolic PA pressure", ">35 mmHg OR TR velocity at rest >2.8 m/s")]),
    T("t11-p36", 36, "Table 11 Evidence-based doses of disease-modifying drugs in key randomized trials in "
                     "patients with heart failure",
      ["Drug", "Starting dose", "Target dose"],
      [("ACE-Is",),
       ("Captopril", "6.25 mg t.i.d.", "50 mg t.i.d."),
       ("Enalapril", "2.5 mg b.i.d.", "10–20 mg b.i.d."),
       ("Lisinopril", "2.5–5 mg o.d.", "20–35 mg o.d."),
       ("Ramipril", "1.25–2.5 mg b.i.d.", "5 mg b.i.d."),
       ("Trandolapril", "0.5 mg o.d.", "4 mg o.d."),
       ("ARNIs",),
       ("Sacubitril–valsartan", None, "97/103 mg b.i.d."),
       ("ARBs",),
       ("Candesartan", "4 mg o.d.", "32 mg o.d."),
       ("Losartan", "(12.5) 25–50 mg o.d.", "150 mg o.d."),
       ("Valsartan", "40 mg b.i.d.", "160 mg b.i.d."),
       ("Beta-blockers",),
       ("Bisoprolol", "1.25 mg o.d.", "10 mg o.d."),
       ("Carvedilol", "3.125 mg b.i.d.", None),
       ("Metoprolol succinate (CR/XL)", "12.5–25 mg o.d.", "200 mg o.d."),
       ("Nebivolol", "1.25 mg o.d.", "10 mg o.d.")]),
    T("t11-p37", 37, "Table 11 Evidence-based doses of disease-modifying drugs in key randomized trials in "
                     "patients with heart failure",
      [None, None, None],
      [("MRAs",),
       ("Steroidal",),
       ("Eplerenone", "25 mg o.d.", "50 mg o.d."),
       ("Spironolactone", None, "50 mg o.d."),
       ("Non-steroidal",),
       ("Finerenone", None, None),
       ("SGLT2-Is",),
       ("Dapagliflozin", "10 mg o.d.", "10 mg o.d."),
       ("Empagliflozin", "10 mg o.d.", "10 mg o.d."),
       ("Other agents",),
       ("Digoxin", "62.5 µg o.d.", "250 µg o.d."),
       ("Digitoxin", "0.07 mg o.d.", "0.1 mg o.d."),
       ("Ivabradine", "5 mg b.i.d.", "7.5 mg b.i.d."),
       ("Vericiguat", "2.5 mg o.d.", "10 mg o.d."),
       ("Hydralazine/isosorbide dinitrate", "37.5 mg t.i.d./20 mg t.i.d.", "75 mg t.i.d./40 mg t.i.d.")],
      continues="t11"),
    # three free lists under three headers, not row-aligned: the left list is scored by label only
    T("t12-p44", 44, "Table 12 Signs, symptoms, and altered laboratory tests in congestion and "
                     "hypoperfusion profiles",
      ["Left-sided congestion", "Right-sided congestion", "Hypoperfusion"],
      L("Dyspnoea", "Orthopnoea", "Cough", "Tachypnoea", "Rales", "S3", "Pleural effusion",
        "Elevated natriuretic peptides")),
    T("t13-p44", 44, "Table 13 SCAI classification for cardiogenic shock", [None, None],
      [("STAGE A", "A patient who is not currently experiencing signs or symptoms of CS but is at risk for "
                   "development of CS."),
       ("STAGE B", "A patient who has clinical evidence of hemodynamic instability (including relative "
                   "hypotension or tachycardia) without hypoperfusion."),
       ("STAGE C", "A patient that manifests with hypoperfusion requiring intervention (inotrope, "
                   "vasopressor, or mechanical support)."),
       ("STAGE D", "A patient that is similar to stage C but deteriorating with failure to respond to "
                   "initial interventions."),
       ("STAGE E", "A patient with refractory shock or cardiac arrest requiring multiple simultaneous acute "
                   "interventions, including CPR.")]),
    T("t14-p52", 52, "Table 14 Criteria for definition of advanced heart failure",
      ["All the following criteria must be present despite FMT, AMT, and GDIT"],
      L("Severe and persistent symptoms of HF (NYHA class III or IV)",
        "Severe cardiac dysfunction defined by at least one of the following", "LVEF ≤30%",
        "Isolated RV failure (e.g. ARVC)", "Non-operable severe valve abnormalities",
        "Non-operable severe congenital abnormalities",
        "Persistently high (or increasing) BNP or NT-proBNP values and severe LV diastolic dysfunction",
        "Episodes of pulmonary or systemic congestion requiring high-dose i.v. diuretics",
        "Severe impairment of exercise capacity with inability to exercise")),
    T("t15-p53", 53, "Table 15 Criteria for high risk of advanced heart failure", [None],
      L("Rule of three criteria (at least 1)", "HFH (≥2 or ≥1 requiring inotropes within the last year)",
        "Diuretic resistance", "Intolerance to neurohormonal drugs with onset of cardiorenal syndrome",
        "I NEED HELP criteria (at least 1)", "Inotropes",
        "NYHA class III/IV or persistently high natriuretic peptides", "End-organ dysfunction (liver, kidney)",
        "EF <20% or poor RV function", "Defibrillator shocks", "HFH >1", "Escalating diuretics",
        "Low blood pressure, high heart rate", "Prognostic medication intolerance or the need to downtitrate")),
    T("t16-p57", 57, "Table 16 Indications and contraindications for implantation of a left ventricular "
                     "assist device",
      ["Indications"],
      L("HF with severely reduced LVEF and one of the following",
        "INTERMACS 1–2 with neurological and other end-organ recovery but no cardiac recovery on temporary MCS",
        "INTERMACS 2–4", "Severe symptoms and signs (NYHA class III/IV; INTERMACS >4)",
        "Unable to exercise due to HF or, if able to perform CPET, with",
        "Repeated HFH within the previous 12 months without an obvious precipitating cause",
        "Contraindications", "Absolute",
        "Severe right ventricular dysfunction despite euvolaemic status",
        "Severe irreversible end-organ (kidney and/or liver) disease", "Severe irreversible neurological disease",
        "Severe pulmonary disease", "Contraindication to long-term oral anticoagulation",
        "Medical non-adherence and/or other psychosocial limitations", "Relative", "Obesity or malnutrition",
        "Musculoskeletal disease that impairs rehabilitation", "Malignancy (depending on type and prognosis)",
        "Severe peripheral arterial disease", "Systemic infection", "Impaired cognitive function", "Frailty")),
    T("t17-p58", 58, "Table 17 Indications and contraindications for heart transplantation", ["Indications"],
      L("Advanced HF and no other therapeutic option (except for durable MCS as BTT)",
        "Absolute contraindications", "Inability to comply with the therapeutic regimen (e.g. dementia)",
        "Serious comorbidities with poor prognosis, not reversible with heart transplantation",
        "Other contraindications", "Active infection", "Severe peripheral arterial or cerebrovascular disease",
        "Elevated pulmonary vascular resistance (if pharmacologically irreversible)", "Cancer",
        "Irreversible liver dysfunction (cirrhosis) or irreversible kidney dysfunction",
        "Systemic disease with multiorgan involvement",
        "Alcohol or substance abuse or active smoking within the past 6 months", "Psychological instability",
        "Insufficient social support to achieve compliant care in the outpatient setting")),
    # The letter column repeats A (Age ≥75 years / Age 65–74 years): only the first A row can be keyed.
    T("t18-p59", 59, "Table 18 Updated definitions for the CHA2DS2-VA score", [None, "Description", "Point"],
      [("C", "Chronic HF stage B, C, D", "1"),
       ("H", "Hypertension", "1"),
       ("A", "Age ≥75 years", "2"),
       ("D", "Diabetes mellitus", "1"),
       ("S", "Stroke/transient ischaemic attack/arterial thromboembolism", "2"),
       ("V", "Vascular disease (CAD and/or PAD)", "1")]),
    T("t19-p63", 63, "Table 19 Selection criteria for mitral transcatheter edge-to-edge repair in heart "
                     "failure with reduced ejection fraction",
      ["Clinical and echocardiographic criteria"],
      L("Optimized FMT and other GDIT (i.e. CRT) if needed", "NYHA class ≥II",
        "At least one HFH within the last year",
        "Increased natriuretic peptide levels (BNP ≥300 pg/mL or NT-proBNP ≥1000 pg/mL)",
        "No stage D (advanced) HF", "No CAD requiring revascularization",
        "No hypertrophic, restrictive, or infiltrative cardiomyopathies", "LVEF 20%–50%", "LVESD ≤70 mm",
        "Anatomy deemed suitable for mitral TEER", "sPAP ≤70 mmHg", "No severe RV dysfunction",
        "No severe aortic and/or tricuspid valve disease")),
    # Category is a merged cell: only the first red flag of each category can be keyed by its row.
    T("t20-p75", 75, "Table 20 ‘Red flags’ for most common forms of cardiac amyloidosis",
      ["Category", "Red flag", "TTR", "AL"],
      [("Extracardiac", "Polyneuropathy", "X", "X"),
       ("Cardiac clinical", "Hypotension or normotension if previously hypertensive", "X", "X"),
       ("ECG", "Pseudo-infarct ECG pattern", "X", "X"),
       ("Laboratory", "Disproportionally elevated NT-proBNP relative to HF severity", "X", "X"),
       ("Echocardiography", "Granular sparkling of myocardium", "X", "X"),
       ("CMR", "Global subendocardial or transmural LGE", "X", "X")]),

    # ------------------------------------------------ tables drawn as graphics (route table-from-image)
    # The labels of these figures are images, so the cells were read off 150-dpi renders.
    T("fig2-hf-stages", 17, "Figure 2 Heart failure stages and classifications", [None, None],
      [("STAGE A", None),  # risk^a
       ("STAGE B", None),  # abnormalities^b, function^c, levels^d
       ("STAGE C", "Individuals with current or prior symptoms and/or signs of HF caused by a structural "
                   "and/or functional cardiac abnormality."),
       ("STAGE D", None)],  # GDIT^e
      kind="figure_table"),
    # Phase 3's goals carry congestion^a. Bullets are left out (as in the other list cells).
    T("fig12-phases-goals", 45, "Figure 12 Phases and goals for in-hospital management of decompensated "
                                "heart failure",
      ["Phases", "Goals"],
      [("Initial management", "Manage life-threatening conditions Treat specific aetiology or precipitating "
                              "factors Initiate haemodynamic stabilization Initiate treatment of "
                              "decongenstion"),
       ("Stabilization", "Consolidate haemodynamic stabilization Attempt full decongestion and initiate oral "
                         "diuretics Initiate and/or optimize FMT Identify HF aetiology and relevant "
                         "comorbidities"),
       ("Pre-discharge and early post-discharge", None)],
      kind="figure_table"),
    # Profile number | profile | description; the time frame is a pyramid beside the rows. The
    # descriptions end in quoted nicknames whose quote glyphs (straight or curly) cannot be read
    # reliably off the image, so they are not scored.
    T("fig17-intermacs", 55, "Figure 17 INTERMACS classification", [None, None, None],
      [("1", "Critical cardiogenic shock", None),
       ("2", "Progressive decline", None),
       ("3", "Stable on inotrope or inotrope dependent", None),
       ("4", "Resting symptoms", None),
       ("5", "Housebound", None),
       ("6", "Exertion limited", None),
       ("7", "Advanced NYHA Class III", None)],
      kind="figure_table"),
    # What? and When? cells all carry footnote letters
    T("fig22-follow-up", 73, "Figure 22 Long-term follow-up of patients with stable heart "
                             "failure—what—when—who",
      [None, "Stage A", "Stage B", "Stage C", "Stage D"],
      [("What", None, None, None, None),
       ("When", None, None, None, None),
       ("Who", "General practitioner/Cardiologist", "Cardiologist/General practitioner",
        "HF-MDT/General practitioner", "HF-MDT/Advanced HF centre /General practitioner/Palliative care")],
      kind="figure_table"),
]

# ---------------------------------------------------------------- figures
# Labelled from each figure (render) without reference to pipeline rules or to other gold sets.
# content_type says what the graphic is; route_class follows from it:
# actionable logic (decision paths, thresholds tied to actions, step sequences) -> flowchart-kept,
# a table drawn as a graphic -> table-from-image, everything else -> illustration-noted.
# The list after the type names other classes a careful reader could defend (ambiguous).
FL, IL, TB = "flowchart-kept", "illustration-noted", "table-from-image"
ROUTE_OF = {"decision_algorithm": FL, "action_steps": FL, "threshold_scale": FL,
            "table_graphic": TB, "concept_diagram": IL, "infographic": IL}
CONTENT = {
    1: ("threshold_scale", [IL, TB]),     # central illustration: therapy bars over the LVEF axis, by class
    2: ("table_graphic", [IL, FL]),       # stage A-D | definition; HFrEF/HFpEF split at LVEF 50%
    3: ("concept_diagram", []),           # pyramid FMT / AMT / GDIT
    4: ("decision_algorithm", []),        # outpatient diagnostic algorithm, NP thresholds by age
    5: ("concept_diagram", []),           # wheel of HFrEF causes
    6: ("concept_diagram", []),           # wheel of HFpEF risk factors
    7: ("action_steps", [IL]),            # history/exam -> ECG/labs -> echo -> additional tests
    8: ("decision_algorithm", [IL]),      # ischaemic aetiology: characterization -> predominant cause
    9: ("decision_algorithm", [IL]),      # arrhythmia / conduction: characterization -> predominant cause
    10: ("decision_algorithm", []),       # CRT indication by QRS width and morphology
    11: ("decision_algorithm", []),       # diagnosing decompensated HF
    12: ("table_graphic", [FL]),          # phase | goals
    13: ("decision_algorithm", []),       # initial management by clinical phenotype
    14: ("threshold_scale", [TB, IL]),    # decongestion targets with optimal/acceptable cut-offs
    15: ("decision_algorithm", []),       # diuretic escalation by natriuresis / urine output
    16: ("decision_algorithm", []),       # triage and referral in advanced HF
    17: ("table_graphic", [IL]),          # INTERMACS profiles 1-7
    18: ("decision_algorithm", []),       # advanced HF treatment by INTERMACS profile
    19: ("decision_algorithm", []),       # CAD management, HFrEF vs HFpEF
    20: ("decision_algorithm", []),       # secondary MR management
    21: ("concept_diagram", [TB]),        # HF team wheel + table of principles
    22: ("table_graphic", [FL]),          # stage A-D x what / when / who
    23: ("decision_algorithm", []),       # cardiac amyloidosis diagnosis and treatment
}
TABLE_REF = {2: "fig2-hf-stages", 12: "fig12-phases-goals", 17: "fig17-intermacs", 22: "fig22-follow-up"}

# Numeric anchors of flowchart figures whose labels are images, or whose text layer is unmapped
# glyphs (every flowchart but Figure 15), read off 150-170 dpi renders. Same rule as the
# text-layer extraction: thresholds, ranges and units; bare step numbers, axis ticks and the
# numbers of superscripted footnotes left out. A value split by a superscript keeps the part before
# it (Figure 11: '≥300^c pg/mL' -> '≥300').
FLOW_ANCHORS = {
    1: [">70 bpm"],
    4: ["≥125 pg/mL", "<50 years", "≥250 pg/mL", "50-74 years", "≥500 pg/mL", "≥75 years", "≥35 pg/mL",
        "<50%", "≥50%"],
    7: [], 8: [],
    9: ["≥10%"],
    10: ["≤35%", "≥150 ms", "130–149 ms", "<130 ms"],
    11: ["≥300"],
    13: [],
    14: ["1–2", "≥30%", "<1500 pg/mL", "<250 pg/mL", "<10", ">5", "<15", "<2", ">130 ms", "<2.8 m/s",
         "<21 mm", ">50%", "<5 B-lines", "<15 B-lines"],
    16: [],
    18: ["3–4", ">4"],
    19: ["≤35%"],
    20: [],
    23: ["2–3", "6–12 months"],
}
