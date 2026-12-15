import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import check_equipment_db as checker  # noqa: E402


def _load_rewrite(device_id: str):
    path = ROOT / "content" / "rewrites" / f"{device_id}.py"
    spec = importlib.util.spec_from_file_location(f"review_{device_id}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.REWRITE


def _table_only(value: str) -> str:
    lines = value.splitlines()
    start = next(
        (index for index, line in enumerate(lines) if line.lstrip().startswith("|")),
        None,
    )
    if start is None:
        return ""
    end = start
    while end < len(lines) and lines[end].lstrip().startswith("|"):
        end += 1
    return "\n".join(lines[start:end])

def _validate_field(rewrite, field: str):
    problems = checker.rich_problems(rewrite[field])
    assert not problems, f"{field}: {problems}"


def test_imaging_rewrite_tables_follow_display_contract():
    for device_id, fields in {
        "xray": ("types",),
        "mammography": ("types", "related_technologies"),
        "ultrasound": ("types", "related_technologies"),
    }.items():
        rewrite = _load_rewrite(device_id)
        for field in fields:
            _validate_field(rewrite, field)


def test_xray_draft_is_limited_to_general_radiography():
    rewrite = _load_rewrite("xray")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()

    for modality in ("ct", "mammography", "fluoroscopy", "dxa"):
        assert modality not in types
        assert modality in related
    assert "digital radiography" in types
    assert "computed radiography" in types


def test_breast_ultrasound_is_not_a_mammography_type():
    rewrite = _load_rewrite("mammography")
    assert "breast ultrasound" not in rewrite["types"].casefold()
    assert "breast ultrasound" in rewrite["related_technologies"].casefold()
    assert "آزمونی مستقل" in rewrite["related_technologies"]


def test_specialty_ultrasound_is_not_mixed_into_general_device_types():
    rewrite = _load_rewrite("ultrasound")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()

    for specialty in ("echocardiography", "ob/gyn", "transvaginal", "transrectal"):
        assert specialty not in types
    for specialty in ("echocardiography", "ob/gyn", "breast ultrasound"):
        assert specialty in related
    assert "مسیر و نوع پروب" in rewrite["related_technologies"]



def test_smbg_and_cgm_are_separate_device_families():
    home = _load_rewrite("home_glucose")
    cgm = _load_rewrite("contine_glucose")
    assert "cgm" not in _table_only(home["types"]).casefold()
    assert "مایع بینابینی" in home["related_technologies"]
    assert "implantable cgm" in cgm["types"].casefold()
    for research_type in ("laser-based", "non-invasive", "combination"):
        assert research_type not in cgm["types"].casefold()
    assert "پژوهشی" in cgm["related_technologies"]


def test_diagnostic_ecg_and_ambulatory_monitoring_are_separated():
    ecg = _load_rewrite("ecg")
    monitors = _load_rewrite("ecg_monitors")
    ecg_types = _table_only(ecg["types"]).casefold()
    monitor_types = _table_only(monitors["types"]).casefold()
    assert "holter" not in ecg_types
    assert "ambulatory" not in ecg_types
    assert "holter" in ecg["related_technologies"].casefold()
    for kind in ("holter", "event recorder", "patch monitor"):
        assert kind in monitor_types
    assert "bedside" not in monitor_types


def test_fetal_doppler_is_separate_from_ctg_system():
    fhr = _load_rewrite("fetal_heart_rate")
    ctg = _load_rewrite("fetals")
    fhr_types = _table_only(fhr["types"]).casefold()
    assert "efm" not in fhr_types
    assert "internal" not in fhr_types
    assert "ctg" not in fhr_types
    assert "ctg" in fhr["related_technologies"].casefold()
    assert "انقباضات رحم" in ctg["definition"]


def test_home_blood_pressure_content_prefers_validated_upper_arm_monitor():
    home = _load_rewrite("home_blood")
    types = _table_only(home["types"]).casefold()
    assert "upper-arm" in types
    assert "finger" not in types
    assert "بازویی" in home["definition"]
    assert "انگشتی" in home["related_technologies"]
    _validate_field(home, "types")



def test_dialysis_delivery_system_separates_hemodialysis_and_peritoneal_dialysis():
    rewrite = _load_rewrite("dialysis")
    types = rewrite["types"].casefold()
    related = rewrite["related_technologies"].casefold()
    assert "hemodialysis" in types
    assert "apd cycler" in types
    assert "capd" not in types
    assert "capd" in related
    assert "به دستگاه برقی نیاز ندارد" in rewrite["definition"]
    for component in ("dialyzer", "water treatment", "blood pump"):
        assert component in related


def test_blood_pump_scope_is_extracorporeal_and_not_infusion():
    rewrite = _load_rewrite("blood_pumps")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "roller" in types
    assert "centrifugal" in types
    assert "piston" not in types
    assert "diaphragm" not in types
    assert "infusion pump" in related
    assert "ecmo" in related
    assert "گردش خون" in rewrite["definition"]


def test_infusion_pump_mechanisms_are_separate_from_special_purpose_configurations():
    rewrite = _load_rewrite("infusion_pumps")
    types = rewrite["types"].casefold()
    related = rewrite["related_technologies"].casefold()
    for mechanism in ("volumetric", "syringe", "elastomeric"):
        assert mechanism in types
    for purpose in ("pca", "insulin", "enteral"):
        assert purpose in types
    assert "blood pump" not in types
    assert "blood pump" in related
    assert "سازوکار انتقال مایع" in rewrite["definition"]



def test_home_respiratory_equipment_is_a_collection_not_a_device():
    rewrite = _load_rewrite("home_respiratory_equipment")
    types = rewrite["types"].casefold()
    related = rewrite["related_technologies"].casefold()
    assert "صفحه‌ی مجموعه‌ای" in rewrite["definition"]
    for child in ("oxygen", "nebulizers", "ventilators"):
        assert child in types
    assert "cpap" in related and "bipap" in related
    assert "پالس اکسیمتر" in related


def test_mechanical_ventilator_is_not_conflated_with_pap_devices():
    rewrite = _load_rewrite("ventilators")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "invasive" in types
    assert "non-invasive" in types
    assert "cpap" not in types
    assert "bipap" not in types
    assert "cpap" in related and "bipap" in related
    assert "حالت‌های تهویه" in rewrite["types"]


def test_oxygen_concentrator_types_are_not_mixed_with_delivery_modes_or_sources():
    rewrite = _load_rewrite("oxygen")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "stationary concentrator" in types
    assert "portable oxygen concentrator" in types
    assert "pulse dose" not in types
    assert "medical" not in types
    assert "continuous flow" in related
    assert "compressed oxygen" in related
    assert "liquid oxygen" in related


def test_nebulizer_types_follow_aerosol_generation_mechanism():
    rewrite = _load_rewrite("nebulizers")
    types = _table_only(rewrite["types"]).casefold()
    assert "compressor" in types
    assert "ultrasonic" in types
    assert "mesh" in types
    assert "manual" not in types
    assert "سازگار" in rewrite["definition"]
    _validate_field(rewrite, "types")


def test_diagnostic_spirometer_is_separate_from_incentive_spirometer():
    rewrite = _load_rewrite("spirometer")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "volume-displacement" in types
    assert "flow-sensing" in types
    assert "incentive spirometer" not in types
    assert "incentive spirometer" in related
    assert "وسیله‌ی تمرین" in related
    _validate_field(rewrite, "types")



def test_physical_therapy_page_is_a_collection_and_separates_equipment_groups():
    rewrite = _load_rewrite("physical_therapy")
    types = rewrite["types"].casefold()
    assert "مجموعه‌ی تجهیزات" in rewrite["definition"]
    for group in ("تمرین قدرتی", "تحرک", "تحریک الکتریکی", "عوامل فیزیکی", "ارزیابی"):
        assert group in types
    assert "tens" in types and "ems" in types
    _validate_field(rewrite, "types")


def test_electrotherapy_collection_contains_electrical_modalities_only():
    rewrite = _load_rewrite("electrotherapy")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for modality in ("tens", "nmes", "ems", "fes", "interferential"):
        assert modality in types
    for non_electrical in ("ultrasound", "laser", "shock wave"):
        assert non_electrical not in types
        assert non_electrical in related
    assert "یک دستگاه واحد نیست" in rewrite["definition"]
    _validate_field(rewrite, "types")


def test_tens_is_distinct_from_muscle_stimulation_and_device_form_factors():
    rewrite = _load_rewrite("tens_units")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "تسکین موقت" in rewrite["definition"]
    assert "ems" not in types
    assert "ems" in related
    assert "multi-channel" in types
    assert "pems" not in types
    assert "pacemaker" in rewrite["safety"].casefold()
    _validate_field(rewrite, "types")


def test_ems_separates_rehabilitation_fes_and_nonmedical_conditioning():
    rewrite = _load_rewrite("ems_units")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for modality in ("nmes", "fes", "muscle conditioning"):
        assert modality in types
    assert "home" not in types
    assert "portable" not in types
    assert "tens" in related
    assert "ایمپلنت الکترونیکی" in rewrite["safety"]
    _validate_field(rewrite, "types")



def test_prosthesis_and_orthosis_are_separate_families():
    rewrite = _load_rewrite("prosthes")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "prosthesis" in types
    assert "orthosis" in types
    assert "prosthesis" in rewrite["definition"].casefold()
    assert "orthosis" in rewrite["definition"].casefold()
    assert "external fixator" in related
    assert "پروتز یا ارتز" in related


def test_limb_prosthetics_page_does_not_duplicate_orthotics():
    rewrite = _load_rewrite("prosthetics")
    types = rewrite["types"].casefold()
    related = rewrite["related_technologies"].casefold()
    assert "external limb prosthesis" in rewrite["definition"].casefold()
    for control in ("body-powered", "myoelectric", "passive"):
        assert control in types
    assert "orthosis" not in types
    assert "osseointegration" in related
    assert "پژوهشی" in related


def test_external_fixator_types_follow_frame_configuration():
    rewrite = _load_rewrite("external_fixators")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for frame in ("unilateral", "circular", "hybrid", "hexapod"):
        assert frame in types
    for vague in ("floating", "advanced", "simple"):
        assert vague not in types
    assert "internal fixation" in related
    assert "مسیر پین" in rewrite["safety"]
    assert "تنظیم خودسرانه ممنوع" in rewrite["safety"]
    _validate_field(rewrite, "types")



def test_therapy_laser_separates_treatment_modes_from_hazard_classes():
    rewrite = _load_rewrite("therapy_laser")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "pbm" in types and "lllt" in types
    assert "hilt" in types
    for hazard_class in ("class 1", "class 2", "class 3b", "class 4"):
        assert hazard_class not in types
    assert "continuous wave" in related
    assert "3b" in rewrite["safety"].casefold() and "4" in rewrite["safety"]
    _validate_field(rewrite, "types")


def test_dermatology_laser_excludes_ipl_from_laser_types():
    rewrite = _load_rewrite("derma_laser")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for laser in ("co2", "er:yag", "alexandrite", "nd:yag", "pdl"):
        assert laser in types
    assert "ipl" not in types
    assert "ipl" in related
    assert "non-laser" in related
    _validate_field(rewrite, "types")


def test_dental_laser_types_are_based_on_laser_medium_and_tissue_use():
    rewrite = _load_rewrite("dental_lasers")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for laser in ("diode", "nd:yag", "er:yag", "er,cr:ysgg", "co2"):
        assert laser in types
    assert "pdt" in related
    assert "electrosurgery" in related
    assert "تضمین‌شده نیست" in rewrite["definition"]
    _validate_field(rewrite, "types")


def test_surgical_laser_separates_laser_medium_from_procedure_and_specialty():
    rewrite = _load_rewrite("surgical_laser")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for laser in ("co2", "argon", "diode", "nd:yag", "ho:yag", "excimer"):
        assert laser in types
    for excluded in ("alexandrite", "ruby"):
        assert excluded not in types
    assert "evlt" in related
    assert "procedure" in related
    assert "ipl" in related
    _validate_field(rewrite, "types")



def test_direct_otoscope_is_distinct_from_otoendoscope():
    rewrite = _load_rewrite("otoscope")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "speculum" in rewrite["definition"].casefold()
    assert "external ear canal" in rewrite["definition"].casefold()
    assert "pneumatic" in types
    assert "led" not in types
    assert "otoendoscope" in related
    assert "tympanometer" in related
    _validate_field(rewrite, "types")


def test_ear_endoscope_types_are_scope_configurations_not_imaging_claims():
    rewrite = _load_rewrite("ear_endoscopes")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "rigid" in types
    assert "flexible" in types
    assert "3d" not in types
    assert "direct otoscope" in related
    assert "otomicroscope" in related
    assert "آسیب" in rewrite["definition"]
    _validate_field(rewrite, "types")


def test_general_endoscopy_separates_otoscopy_from_otoendoscopy():
    rewrite = _load_rewrite("endoscopy")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "otoendoscopy" in types
    assert "otoscopy" not in types
    assert "otoscopy" in related
    assert "otoendoscopy" in related
    assert "rigid" in rewrite["definition"].casefold()
    assert "flexible" in rewrite["definition"].casefold()
    _validate_field(rewrite, "types")



def test_blood_analyzers_are_classified_by_device_family_not_test_name():
    rewrite = _load_rewrite("blood_analyzers")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for family in ("hematology analyzer", "clinical chemistry analyzer", "coagulation", "blood gas analyzer", "immunoassay analyzer"):
        assert family in types
    for test_name in ("cbc", "pt/inr", "aptt", "electrolyte"):
        assert test_name not in types
        assert test_name in related
    assert "اصل تحلیلی" in rewrite["definition"]
    _validate_field(rewrite, "types")


def test_spectrophotometer_separates_spectral_range_from_optical_configuration():
    rewrite = _load_rewrite("spectrophotometers")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for feature in ("uv-visible", "near-infrared", "single-beam", "double-beam", "diode-array"):
        assert feature in types
    assert "fluorescence" not in types
    assert "fluorometer" in related
    assert "chemistry analyzer" in related
    _validate_field(rewrite, "types")


def test_electrophoresis_instrument_separates_format_from_method_and_application():
    rewrite = _load_rewrite("electrophoresis")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "slab-gel" in types
    assert "capillary electrophoresis" in types
    for method in ("isoelectric focusing", "2d electrophoresis"):
        assert method not in types
        assert method in related
    for assay in ("spep", "immunofixation"):
        assert assay in related
    assert "electron microscopy" not in related
    _validate_field(rewrite, "types")



def test_laryngoscope_is_airway_intubation_equipment():
    rewrite = _load_rewrite("laryngoscope")
    types = rewrite["types"].casefold()
    related = rewrite["related_technologies"].casefold()
    assert "upper airway" in rewrite["definition"].casefold()
    assert "tracheal tube" in rewrite["definition"].casefold()
    for kind in ("direct rigid", "video laryngoscope", "flexible"):
        assert kind in types
    assert "macintosh" in types and "miller" in types
    assert "bronchoscope" in related
    assert "stylet" in related
    _validate_field(rewrite, "types")


def test_pacemaker_is_distinct_from_icd_and_temporary_pacing():
    rewrite = _load_rewrite("pacemaker")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for kind in ("single-chamber", "dual-chamber", "crt-p", "leadless"):
        assert kind in types
    assert "temporary" not in types
    assert "temporary" in related
    assert "icd" in related
    assert "شوک درمانی" in rewrite["definition"]
    assert "icd" in rewrite["definition"].casefold()
    _validate_field(rewrite, "types")


def test_implantable_record_is_icd_not_generic_implantable_device():
    rewrite = _load_rewrite("implantable")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for kind in ("transvenous icd", "subcutaneous icd", "extravascular icd", "crt-d"):
        assert kind in types
    for excluded in ("temporary", "leadless pacemaker"):
        assert excluded not in types
    assert "pacemaker" in related
    assert "wearable cardioverter" in related
    assert "loop recorder" in related
    assert "defibrillation" in rewrite["definition"].casefold()
    _validate_field(rewrite, "types")



def test_ct_scanner_architecture_is_separate_from_exam_protocols():
    rewrite = _load_rewrite("ct_scan")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for architecture in ("single-slice", "multidetector", "dual-energy"):
        assert architecture in types
    for protocol in ("cta", "hrct", "low-dose", "ct perfusion"):
        assert protocol not in types
        assert protocol in related
    assert "cbct" in related
    _validate_field(rewrite, "types")


def test_fluoroscopy_separates_installation_detector_and_acquisition_mode():
    rewrite = _load_rewrite("fluoroscopy")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for system in ("fixed", "mobile c-arm", "mini c-arm"):
        assert system in types
    for feature in ("pulsed", "continuous", "flat-panel", "image intensifier"):
        assert feature not in types
        assert feature in related
    assert "dsa" in related
    _validate_field(rewrite, "types")
    _validate_field(rewrite, "related_technologies")


def test_panorama_is_2d_and_cbct_is_a_separate_modality():
    rewrite = _load_rewrite("panoramic")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "digital panoramic" in types
    assert "film-based panoramic" in types
    assert "cbct" not in types
    assert "3d" not in types
    assert "cbct" in related
    assert "cephalometric" in related
    assert "2d" in rewrite["definition"].casefold()
    _validate_field(rewrite, "types")



def test_echocardiography_is_a_specialized_ultrasound_application():
    rewrite = _load_rewrite("echocardiography")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "specialized cardiac ultrasound" in rewrite["definition"].casefold()
    for method in ("tte", "tee", "doppler", "stress", "3d"):
        assert method in types
    assert "cardiac mri" in related
    assert "cardiac ct" in related
    _validate_field(rewrite, "types")


def test_obgyn_ultrasound_separates_probe_routes_and_imaging_modes():
    rewrite = _load_rewrite("obgyn")
    types = rewrite["types"].casefold()
    related = rewrite["related_technologies"].casefold()
    for route in ("transabdominal", "transvaginal", "transperineal"):
        assert route in types
    for mode in ("2d", "3d/4d", "doppler"):
        assert mode in types
    table = _table_only(rewrite["types"]).casefold()
    assert "portable" not in table and "stationary" not in table
    assert "ctg" in related
    assert "پرتو یونیزان" in rewrite["definition"]
    _validate_field(rewrite, "types")


def test_ultrasound_description_does_not_claim_unconditional_safety():
    rewrite = _load_rewrite("ultrasound")
    definition = rewrite["definition"]
    assert "پرتو یونیزان استفاده نمی‌کند" in definition
    assert "دارای اندیکاسیون" in definition and "حداقل توان/زمان" in definition



def test_ctg_separates_external_fhr_toco_and_internal_sensors():
    rewrite = _load_rewrite("fetals")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "cardiotocography" in rewrite["definition"].casefold()
    assert "doppler" in types and "toco" in types
    assert "fetal scalp electrode" in types
    assert "intrauterine pressure catheter" in types
    assert "fetal doppler" in related
    assert "neonatal monitor" in related
    assert "iupc" in types
    _validate_field(rewrite, "types")


def test_neonatal_monitor_is_postnatal_and_not_a_collection_of_parameters():
    rewrite = _load_rewrite("neonatal_monitors")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "after birth" in rewrite["definition"].casefold()
    for kind in ("multiparameter", "cardiorespiratory", "apnea", "neonatal pulse oximeter"):
        assert kind in types
    assert "incubator" not in types and "warmer" not in types
    assert "incubator" in related and "radiant warmer" in related
    assert "ctg" in related
    _validate_field(rewrite, "types")


def test_maternal_equipment_page_is_a_collection_and_separates_patient_groups():
    rewrite = _load_rewrite("maternal")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "collection" in rewrite["definition"].casefold()
    for group in ("maternal", "fetal", "ob/gyn", "neonatal"):
        assert group in types
    assert "ctg" in related
    assert "neonatal monitor" in related
    _validate_field(rewrite, "types")



def test_external_defibrillator_is_separate_from_implantable_icd():
    rewrite = _load_rewrite("defibr")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "external defibrillator" in rewrite["definition"].casefold()
    assert "aed" in types
    assert "manual external defibrillator" in types
    assert "icd" not in types
    assert "implantable cardioverter-defibrillator" in related
    assert "wearable cardioverter" in related
    assert "pacemaker" in related
    assert "synchronized cardioversion" in related
    _validate_field(rewrite, "types")



def test_dental_unit_types_are_installation_configurations_not_feature_tiers():
    rewrite = _load_rewrite("dental_units")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for kind in ("fixed integrated unit", "mobile dental unit", "portable dental unit"):
        assert kind in types
    for tier in ("advanced", "digital", "surgical"):
        assert tier not in types
    assert "delivery layout" in related
    assert "cad/cam" in related
    assert "intraoral" in related
    _validate_field(rewrite, "types")


def test_dermatoscope_types_separate_polarization_contact_and_digital_axes():
    rewrite = _load_rewrite("dermatoscopes")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for mode in ("non-polarized", "polarized contact", "polarized non-contact", "digital"):
        assert mode in types
    for feature in ("led", "zoom", "stationary", "smartphone"):
        assert feature not in types
    assert "skin biopsy" in related
    assert "histopathology" in related
    assert "تشخیص قطعی" in rewrite["definition"]
    _validate_field(rewrite, "types")


def test_electrocautery_legacy_record_is_an_electrosurgical_generator():
    rewrite = _load_rewrite("electrocautery")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for mode in ("monopolar", "bipolar", "combined"):
        assert mode in types
    for excluded in ("direct current", "alternating current", "plasma"):
        assert excluded not in types
    assert "electrosurgical unit" in rewrite["definition"].casefold()
    assert "thermalcautery" not in rewrite["definition"].casefold()
    assert "thermocautery" in related
    assert "argon plasma coagulation" in related
    assert "پلیت برگشت" in rewrite["safety"]
    _validate_field(rewrite, "types")



def test_ophthalmoscope_separates_direct_and_indirect_fundus_exam():
    rewrite = _load_rewrite("ophthalmoscope")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "fundus" in rewrite["definition"].casefold()
    assert "direct ophthalmoscope" in types
    assert "binocular indirect ophthalmoscope" in types
    assert "fundus camera" in related
    assert "oct" in related
    assert "slit lamp" in related
    _validate_field(rewrite, "types")


def test_slit_lamp_separates_exam_platform_from_accessories():
    rewrite = _load_rewrite("slit_lamp")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "table-mounted" in types
    assert "portable" in types
    assert "digital imaging" in types
    assert "confocal" not in types and "laser" not in types
    assert "goldmann" in related
    assert "gonioscopy" in related
    assert "oct" in related
    _validate_field(rewrite, "types")


def test_tonometer_separates_iop_methods_and_not_diagnose_glaucoma_alone():
    rewrite = _load_rewrite("tonometer")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for method in ("goldmann", "perkins", "air-puff", "rebound", "dynamic contour"):
        assert method in types
    assert "ocular response analyzer" in related
    assert "pachymetry" in related
    assert "به‌تنهایی" in rewrite["definition"]
    assert "گلوکوم" in rewrite["definition"]
    _validate_field(rewrite, "types")



def test_emg_separates_muscle_recording_from_nerve_conduction_studies():
    rewrite = _load_rewrite("emg")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for method in ("needle", "surface emg", "single-fiber", "high-density"):
        assert method in types
    assert "ncs" not in types
    assert "nerve conduction study" in related
    assert "ncs" in rewrite["definition"].casefold()
    _validate_field(rewrite, "types")


def test_mri_separates_field_strength_geometry_and_exam_protocols():
    rewrite = _load_rewrite("mri")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for scanner in ("low-field", "1.5 t", "3 t", "ultra-high-field", "closed-bore", "open-bore"):
        assert scanner in types
    for protocol in ("functional mri", "dwi", "mra", "mrs"):
        assert protocol not in types
        assert protocol in related
    assert "پرتو یونیزان استفاده نمی‌کند" in rewrite["definition"]
    assert "mr conditional" in rewrite["safety"].casefold()
    _validate_field(rewrite, "types")


def test_patient_lifts_separate_lift_architecture_from_drive_mechanism():
    rewrite = _load_rewrite("patient_lifts")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for kind in ("mobile floor lift", "ceiling", "sit-to-stand"):
        assert kind in types
    for mechanism in ("manual", "hydraulic", "electric"):
        assert mechanism not in types
        assert mechanism in related
    assert "sling" in related
    assert "safe working load" in rewrite["safety"].casefold()
    _validate_field(rewrite, "types")


def test_pressure_relief_surfaces_separate_reactive_active_and_specialty_systems():
    rewrite = _load_rewrite("pressure_relief")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for surface in ("high-specification foam", "static air", "alternating-pressure", "low-air-loss", "air-fluidized"):
        assert surface in types
    assert "heel offloading" in related
    assert "repositioning" in related
    assert "جایگزین" in rewrite["definition"]
    _validate_field(rewrite, "types")


def test_robotic_surgery_is_surgeon_controlled_and_brand_agnostic():
    rewrite = _load_rewrite("robo_surgical")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "surgeon" in rewrite["definition"].casefold()
    assert "not" in rewrite["definition"].casefold() and "autonomous" in rewrite["definition"].casefold()
    assert "master" in types and "navigation" in types
    for brand in ("da vinci", "versius", "monarch"):
        assert brand not in types
    assert "monarch" in related and "ion" in related
    assert "bronchoscopy" in related
    _validate_field(rewrite, "types")


def test_tms_separates_pulse_protocols_from_coil_and_navigation():
    rewrite = _load_rewrite("tms_machines")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for protocol in ("single-pulse", "paired-pulse", "repetitive", "theta-burst"):
        assert protocol in types
    assert "deep tms" not in types and "navigated tms" not in types
    for feature in ("deep tms", "navigated tms", "tdcs", "ect", "dbs"):
        assert feature in related
    assert "seizure" in rewrite["safety"].casefold()
    assert "hearing protection" in rewrite["safety"].casefold()
    _validate_field(rewrite, "types")



def test_general_xray_scope_and_current_patient_shielding_guidance():
    rewrite = _load_rewrite("xray")
    related = rewrite["related_technologies"].casefold()
    safety = rewrite["safety"].casefold()
    assert "general radiography" in rewrite["definition"].casefold()
    for modality in ("ct", "mammography", "fluoroscopy", "dxa"):
        assert modality in related
    assert "شیلد بیمار" in safety
    assert "روتین" in safety
    assert "کنترل خودکار تابش" in safety
    assert "کارکنان" in rewrite["safety"]
    assert "اپرون" not in safety
    _validate_field(rewrite, "safety")


def test_ct_safety_uses_protocol_optimization_and_dose_indices():
    rewrite = _load_rewrite("ct_scan")
    safety = rewrite["safety"].casefold()
    for term in ("ctdivol", "dlp", "اسکن", "شیلد", "ماده‌ی حاجب"):
        assert term in safety
    assert "روتین" in safety
    assert "خودکار" in safety
    assert "اندیکاسیون بالینی" in rewrite["safety"]
    _validate_field(rewrite, "safety")


def test_mammography_does_not_overstate_cyst_characterization_or_contraindications():
    rewrite = _load_rewrite("mammography")
    definition = rewrite["definition"].casefold()
    related = rewrite["related_technologies"].casefold()
    safety = rewrite["safety"]
    assert "غربالگری" in definition and "تشخیصی" in definition
    assert "کیست" in definition and "توده‌ی جامد" in definition
    assert "breast ultrasound" in related
    assert "به‌تنهایی همیشه" in rewrite["definition"]
    assert "تا بهبودی کامل" not in safety
    assert "منع مطلق" in safety
    _validate_field(rewrite, "safety")


def test_fluoroscopy_safety_covers_patient_dose_and_occupational_protection():
    rewrite = _load_rewrite("fluoroscopy")
    safety = rewrite["safety"].casefold()
    for term in ("نرخ پالس", "نرخ فریم", "collimation", "cumulative air kerma", "kap/dap", "دوزیمتر", "شیلد"):
        assert term in safety
    assert "سقفی" in safety
    _validate_field(rewrite, "safety")


def test_panorama_uses_current_dental_patient_shielding_guidance():
    rewrite = _load_rewrite("panoramic")
    safety = rewrite["safety"].casefold()
    related = rewrite["related_technologies"].casefold()
    assert "cbct" in related
    assert "ada" in safety and "aaomr" in safety
    assert "تیروئید" in safety and "نمی‌شوند" in safety
    assert "روتین" in safety
    assert "میدان تابش" in safety
    _validate_field(rewrite, "safety")



def test_ultrasound_safety_uses_alara_and_correct_probe_disinfection():
    rewrite = _load_rewrite("ultrasound")
    safety = rewrite["safety"].casefold()
    for term in ("alara", "thermal index", "mechanical index", "low-level disinfection", "high-level disinfection", "single-use"):
        assert term in safety
    assert "پوشش پروب جایگزین hld نیست" in safety
    _validate_field(rewrite, "safety")


def test_obgyn_ultrasound_avoids_routine_spectral_doppler_and_reprocesses_internal_probe():
    rewrite = _load_rewrite("obgyn")
    safety = rewrite["safety"].casefold()
    for term in ("spectral doppler", "thermal index", "high-level disinfection", "single-use"):
        assert term in safety
    assert "روتین" in safety and "اندیکاسیون روشن" in safety
    assert "m-mode" in safety and "b-mode" in safety
    _validate_field(rewrite, "safety")


def test_echo_distinguishes_tte_external_and_tee_internal_probe_processing():
    rewrite = _load_rewrite("echocardiography")
    safety = rewrite["safety"].casefold()
    assert "tte" in safety and "low-level disinfection" in safety
    assert "tee" in safety and "high-level disinfection" in safety
    assert "single-use cover" in safety
    _validate_field(rewrite, "safety")


def test_fetal_doppler_is_not_a_mini_ctg_and_warns_against_untrained_otc_use():
    rewrite = _load_rewrite("fetal_heart_rate")
    structure = rewrite["structure"].casefold()
    safety = rewrite["safety"].casefold()
    assert "toco" not in structure and "fetal scalp electrode" not in structure
    assert "otc" in safety and "آموزش‌ندیده" in safety
    assert "در نظر گرفته نشده‌اند" in safety and "ctg" in safety
    _validate_field(rewrite, "structure")
    _validate_field(rewrite, "safety")


def test_ctg_explains_indirect_toco_and_context_dependent_interpretation():
    rewrite = _load_rewrite("fetals")
    definition = rewrite["definition"].casefold()
    safety = rewrite["safety"].casefold()
    assert "غیرمستقیم" in definition and "does not directly measure" in definition
    assert "maternal pulse" in safety
    assert "antepartum" in safety and "intrapartum" in safety
    assert "تشخیص قطعی نیست" in rewrite["definition"]
    _validate_field(rewrite, "safety")



def test_pet_uses_positron_annihilation_and_coincidence_detection():
    rewrite = _load_rewrite("pet_scan")
    operation = rewrite["operation"].casefold()
    assert "پوزیترون" in operation
    assert "annihilation" in operation
    assert "coincidence" in operation
    assert "511 kev" in operation
    assert "دو فوتون" in operation
    _validate_field(rewrite, "operation")


def test_pet_distinguishes_standalone_hybrid_and_spect_modalities():
    rewrite = _load_rewrite("pet_scan")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "standalone pet" in types
    assert "pet/ct" in types and "pet/mr" in types
    assert "portable" not in types
    assert "spect" in related and "gamma camera" in related
    assert "مدالیته‌ی جداگانه" in related
    _validate_field(rewrite, "types")


def test_pet_safety_accounts_for_radiotracer_and_ct_dose_and_tracer_specific_prep():
    rewrite = _load_rewrite("pet_scan")
    safety = rewrite["safety"].casefold()
    for term in ("alara", "pet/ct"):
        assert term in safety
    assert "نوع ردیاب" in safety and "رادیودارو" in safety and "بارداری" in safety and "شیردهی" in safety
    assert "پرتو" in safety
    _validate_field(rewrite, "safety")


def test_pet_does_not_equate_increased_uptake_with_cancer():
    rewrite = _load_rewrite("pet_scan")
    advantages = rewrite["advantages_disadvantages"]
    assert "التهاب" in advantages and "عفونت" in advantages
    assert "تشخیص قطعی بدخیمی نیست" in advantages
    _validate_field(rewrite, "advantages_disadvantages")



def test_endoscopy_reprocessing_distinguishes_flexible_scopes_and_critical_accessories():
    rewrite = _load_rewrite("endoscopy")
    safety = rewrite["safety"].casefold()
    for term in ("high-level disinfection", "single-use", "aer"):
        assert term in safety
    assert "اسکوپ‌های انعطاف‌پذیر" in rewrite["safety"]
    assert "آزمون نشتی" in safety
    assert "استریل شوند" in safety
    assert "لاپاراسکوپ" in rewrite["safety"]
    _validate_field(rewrite, "safety")


def test_tonometer_uses_current_lld_guidance_and_escalates_for_infection_risk():
    rewrite = _load_rewrite("tonometer")
    safety = rewrite["safety"].casefold()
    for term in ("low-level disinfection", "high-level disinfection", "single-use tip", "aao/ags", "2026"):
        assert term in safety
    assert "hld روتین را توصیه نمی‌کند" in safety
    assert "گلوکوم" in rewrite["definition"]
    _validate_field(rewrite, "safety")



def test_blood_analyzer_safety_covers_specimens_aerosols_sharps_and_quality():
    rewrite = _load_rewrite("blood_analyzers")
    safety = rewrite["safety"].casefold()
    for term in ("ppe", "sharps container", "sds", "carryover"):
        assert term in safety
    assert "آئروسل" in safety
    assert "نمونه‌ی خون" in rewrite["safety"]
    assert "کنترل داخلی" in rewrite["safety"]
    _validate_field(rewrite, "safety")


def test_spectrophotometer_safety_covers_uv_interlocks_solvents_and_cuvettes():
    rewrite = _load_rewrite("spectrophotometers")
    safety = rewrite["safety"].casefold()
    for term in ("uv", "interlock", "sds", "cuvette"):
        assert term in safety
    assert "خاموش" in safety
    _validate_field(rewrite, "safety")


def test_electrophoresis_safety_covers_high_voltage_and_chemical_hazards():
    rewrite = _load_rewrite("electrophoresis")
    safety = rewrite["safety"].casefold()
    for term in ("high voltage", "power off", "acrylamide", "ethidium bromide", "uv"):
        assert term in safety
    assert "ولتاژ بالا" in safety
    _validate_field(rewrite, "safety")



def test_ecg_limits_automated_diagnosis_and_separates_short_recording():
    rewrite = _load_rewrite("ecg")
    definition = rewrite["definition"]
    types = rewrite["types"]
    assert "۱۰ الکترود" in types and "۱۲ لید" in types
    assert "تشخیص قطعی" in definition
    assert "ecg_monitors" in types
    _validate_field(rewrite, "types")


def test_home_blood_pressure_uses_validated_upper_arm_and_correct_measurement_protocol():
    rewrite = _load_rewrite("home_blood")
    safety = rewrite["safety"]
    for term in ("۳۰ دقیقه", "۵ دقیقه", "هم‌سطح قلب", "دو بار", "یک دقیقه", "سالانه"):
        assert term in safety
    assert "کالیبراسیون خانگی" in safety
    _validate_field(rewrite, "safety")


def test_automatic_bp_uses_oscillometric_method_and_correct_cuff_fit():
    rewrite = _load_rewrite("automatic_pressure")
    definition = rewrite["definition"].casefold()
    safety = rewrite["safety"]
    assert "oscillometric" in definition
    assert "کاف" in safety and "اعتبارسنجی بالینی" in safety
    assert "۵ دقیقه" in safety and "هم‌سطح قلب" in safety
    _validate_field(rewrite, "safety")


def test_pulse_oximetry_discloses_skin_pigmentation_and_signal_limitations():
    rewrite = _load_rewrite("pulse_oximetry")
    safety = rewrite["safety"].casefold()
    for term in ("پرفیوژن", "حرکت", "رنگدانه‌ی پوست", "بیش‌برآورد", "نور محیط"):
        assert term in safety
    assert "به یک عدد" in safety
    assert "اندازه‌گیری مستقیم گاز خون" in rewrite["definition"]
    _validate_field(rewrite, "safety")



def test_eeg_separates_evoked_potentials_and_sleep_studies_from_eeg_types():
    rewrite = _load_rewrite("eeg")
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "routine eeg" in types and "video eeg" in types
    assert "ambulatory eeg" in types and "sleep-deprived eeg" in types
    assert "evoked potentials" not in types
    assert "sleep apnea" not in types and "narcolepsy" not in types
    assert "psg" in related and "mslt" in related and "sep" in related
    _validate_field(rewrite, "types")


def test_eeg_acquisition_system_uses_variable_10_20_montage_not_fixed_electrode_count():
    rewrite = _load_rewrite("eeg_machines")
    definition = rewrite["definition"]
    types = _table_only(rewrite["types"]).casefold()
    assert "10–20" in definition or "10-20" in definition
    assert "تعداد کانال‌ها" in definition
    assert "19 تا 21 الکترود" not in types
    assert "تقویت‌کننده" in definition
    _validate_field(rewrite, "types")


def test_polysomnography_distinguishes_full_psg_hsat_and_mslt():
    rewrite = _load_rewrite("polysomnography")
    definition = rewrite["definition"].casefold()
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    for channel in ("eeg", "eog", "emg", "ecg", "spo₂"):
        assert channel in definition
    assert "attended in-lab psg" in types
    assert "home psg" not in types
    assert "home sleep apnea test" in related and "mslt" in related
    assert "نارکولپسی" in rewrite["definition"] and "به‌تنهایی" in rewrite["definition"]
    _validate_field(rewrite, "types")



def test_spirometer_quality_assurance_distinguishes_daily_verification_from_calibration():
    rewrite = _load_rewrite("spirometer")
    safety = rewrite["safety"].casefold()
    related = rewrite["related_technologies"].casefold()
    assert "روزانه" in safety and "۳" in safety
    assert "verification" in safety and "recalibration" in safety
    assert "incentive spirometer" in related
    _validate_field(rewrite, "safety")


def test_audiometer_distinguishes_device_from_audiogram_output():
    rewrite = _load_rewrite("audiogram")
    definition = rewrite["definition"]
    types = _table_only(rewrite["types"]).casefold()
    related = rewrite["related_technologies"].casefold()
    assert "آدیومتر" in definition and "آدیوگرام" in definition
    assert "air conduction" in types and "bone conduction" in types
    assert "audiogram" in related and "oae" in related and "abr" in related
    _validate_field(rewrite, "types")


def test_smbg_safety_uses_control_solution_and_single_patient_lancet():
    rewrite = _load_rewrite("portable_glucose")
    safety = rewrite["safety"].casefold()
    assert "control solution" in safety
    assert "sharps" in safety and "تاریخ‌دار" in safety
    assert "کالیبراسیون دستگاه یکسان نیست" in safety
    _validate_field(rewrite, "safety")


def test_cgm_distinguishes_interstitial_glucose_and_device_specific_calibration():
    rewrite = _load_rewrite("contine_glucose")
    definition = rewrite["definition"].casefold()
    safety = rewrite["safety"].casefold()
    assert "مایع بینابینی" in definition
    assert "factory-calibrated" in safety
    assert "fingerstick" in safety
    assert "همه‌ی مدل‌ها" in safety
    _validate_field(rewrite, "safety")



def test_manual_bp_is_operator_dependent_and_uses_korotkoff_technique():
    rewrite = _load_rewrite("manual_pressure")
    definition = rewrite["definition"]
    safety = rewrite["safety"]
    assert "Korotkoff sounds" in definition
    assert "وابسته است" in definition and "تضمین‌کننده‌ی دقت بالاتر نیست" in definition
    assert "۲ تا ۳ میلی‌متر جیوه" in safety
    _validate_field(rewrite, "safety")


def test_audiometry_equipment_is_a_collection_not_an_audiogram_or_single_audiometer():
    rewrite = _load_rewrite("audiometry_equipment")
    definition = rewrite["definition"]
    types = _table_only(rewrite["types"]).casefold()
    assert "خانواده" in definition and "آدیوگرام نمودار" in definition
    for device in ("pure-tone audiometer", "tympanometer", "oae", "abr/assr"):
        assert device in types
    _validate_field(rewrite, "types")


def test_ecg_monitoring_includes_event_logging_and_device_specific_limits():
    rewrite = _load_rewrite("ecg_monitors")
    safety = rewrite["safety"]
    assert "event marker" in safety and "زمان علائم" in safety
    assert "مدل وابسته است" in safety
    assert "ارزیابی فوری" in safety
    _validate_field(rewrite, "safety")
