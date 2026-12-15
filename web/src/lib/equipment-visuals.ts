/** Display-only names and device-specific line icons; IDs follow the shared catalog. */
export const equipmentVisuals: Record<string, { english: string; path: string }> = {
  "xray": {
    "english": "X-ray",
    "path": "M5 27h22M8 27V8h9v6h-9M17 11h5l3 3-3 3h-5M20 19l-4 5m7-5 1 5"
  },
  "ct_scan": {
    "english": "CT Scanner",
    "path": "M7 26V15a9 9 0 0 1 18 0v11M10 26h12M16 6a9 9 0 0 1 0 18 9 9 0 0 1 0-18M13 16h14v3H13"
  },
  "mri": {
    "english": "MRI Scanner",
    "path": "M5 26V7h19l3 5v14H5zM16 9a7 7 0 1 0 0 14 7 7 0 0 0 0-14M14 17h15v3H14M25 7v5"
  },
  "ultrasound": {
    "english": "Ultrasound",
    "path": "M7 4h18v13H7zM10 8q5-5 11 3l-6 3zM16 17v5M8 22h16v5H8zM25 12q5 0 4 7l-3 3"
  },
  "mammography": {
    "english": "Mammography",
    "path": "M8 28h16M12 28V4h9v5h-5M16 9v6h8M16 20h8M24 15v5M12 24h6"
  },
  "fluoroscopy": {
    "english": "Fluoroscopy",
    "path": "M9 27h15M14 27v-4M23 7a10 10 0 1 0 0 16M23 7h5v4h-5zM23 19h5v4h-5zM8 16h19"
  },
  "pet_scan": {
    "english": "PET Scanner",
    "path": "M5 26V6h22v20M16 9a7 7 0 1 0 0 14 7 7 0 0 0 0-14M16 16h12v3H16M16 11v2m-5 3h2m3 5v-2"
  },
  "blood_analyzers": {
    "english": "Blood Analyzer",
    "path": "M4 7h24v19H4zM7 10h10v7H7zM20 10h5v4h-5zM19 19h6v4h-6zM8 21h7M11 3v4m4-4v4"
  },
  "electrophoresis": {
    "english": "Electrophoresis",
    "path": "M4 11h24v14H4zM8 15h16v6H8zM12 15v6m4-6v6m4-6v6M8 11V6h6m8 5V6h-4M6 6h4m-2-2v4M23 6h4"
  },
  "spectrophotometers": {
    "english": "Spectrophotometer",
    "path": "M4 9h24v17H4zM7 12h11v7H7zM21 13h4v4h-4zM21 21h4M8 16l3-2 3 3 2-1M10 9V5h6v4"
  },
  "ecg": {
    "english": "ECG",
    "path": "M4 6h24v15H4zM7 14h4l2-5 4 10 3-5h5M9 21v5h14v-5"
  },
  "echocardiography": {
    "english": "Echocardiography",
    "path": "M4 5h20v16H4zM14 17l-6-5q-3-5 2-6 3 0 4 3 1-3 4-3 5 1 2 6zM24 13q6 0 4 9l-3 3M8 25h12"
  },
  "eeg": {
    "english": "EEG",
    "path": "M5 26h22M6 22V8h20v14zM9 12l2-2 2 4 3-4 3 4 3-2M9 18l4-2 3 3 4-3 3 1"
  },
  "emg": {
    "english": "EMG",
    "path": "M5 6h22v14H5zM8 14h4l2-5 2 9 3-6 2 2h3M10 24l5-4m5 4 4-4M10 24v3m10-3v3"
  },
  "spirometer": {
    "english": "Spirometer",
    "path": "M6 12h14v15H6zM9 15h8v5H9zM20 17q7 0 7-7V6h-8v4h8M10 24h6"
  },
  "polysomnography": {
    "english": "Polysomnography",
    "path": "M4 8h24v16H4zM7 13h5l2-3 3 5h8M7 19h18M8 28h16M16 24v4M22 4a3 3 0 1 0 4 4"
  },
  "pulse_oximetry": {
    "english": "Pulse Oximeter",
    "path": "M7 8q0-4 5-4h9q5 0 5 5v11q0 5-5 5h-9q-5 0-5-5zM11 8h11v9H11zM13 13h2l2-3 2 3h1M11 25h11"
  },
  "endoscopy": {
    "english": "Endoscope",
    "path": "M5 5h17v12H5zM8 8h11v6H8zM22 13q7 0 5 9t-10 3q-4-3 0-5M10 17v8M6 25h8"
  },
  "otoscope": {
    "english": "Otoscope",
    "path": "M12 27h7V13h-7zM9 13h13l4-5-5-4H12l-3 4zM22 8h7M14 17h3"
  },
  "audiogram": {
    "english": "Audiometer",
    "path": "M7 17V12a9 9 0 0 1 18 0v5M7 16H4v8h6v-8zM25 16h3v8h-6v-8zM12 24h8M16 3v3"
  },
  "laryngoscope": {
    "english": "Laryngoscope",
    "path": "M8 28h6V14H8zM11 14V7h5q7 0 10-4M16 10q7 0 12-5M9 18h4m-4 4h4"
  },
  "ophthalmoscope": {
    "english": "Ophthalmoscope",
    "path": "M12 28h7V14h-7zM10 14V5h11v9zM15.5 7a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5M19 17h2"
  },
  "tonometer": {
    "english": "Tonometer",
    "path": "M5 25h22M10 25V8h9v10h-9zM19 12h8M19 15h8M14 10v6M26 12v3"
  },
  "slit_lamp": {
    "english": "Slit Lamp",
    "path": "M4 27h24M8 27V7h5v14H8M13 11h9M22 6v14M25 9v8M17 11v6M19 20h9"
  },
  "surgical_instruments": {
    "english": "Surgical Instruments",
    "path": "M5 25 24 6l3 3-19 19zM19 8l4-4 5 5-4 4M7 4l9 12M4 7l8 8M19 21l7 7"
  },
  "electrocautery": {
    "english": "Electrosurgery Unit",
    "path": "M4 7h21v17H4zM7 10h12v6H7zM8 20h9M21 19h2M25 13q6 2 3 8l-5 7"
  },
  "surgical_laser": {
    "english": "Surgical Laser",
    "path": "M5 8h14v20H5zM8 11h8v6H8zM19 11l9-5M24 8l4 4M27 14l2 4m-5-2 1 4M9 24h6"
  },
  "infusion_pumps": {
    "english": "Infusion Pump",
    "path": "M16 3v26M8 5h16M10 8h12v14H10zM13 11h6v5h-6zM13 19h6M22 17q7 4 2 10"
  },
  "blood_pumps": {
    "english": "Blood Pump",
    "path": "M5 6h22v21H5zM16 9a7 7 0 1 0 0 14 7 7 0 0 0 0-14M16 12v8m-4-4h8M5 11H2m25 11h3"
  },
  "robo_surgical": {
    "english": "Robotic Surgery",
    "path": "M5 28h22M9 28v-7h7l4-8-8-5 3-5 12 7-7 13h-4M12 8l-6 5 3 3 5-4M26 10l3 2"
  },
  "prosthes": {
    "english": "Prostheses & Orthoses",
    "path": "M11 3h10l-2 9 3 8-3 8h-9l3-4-1-8zM12 12h7M13 20h8"
  },
  "physical_therapy": {
    "english": "Physiotherapy Unit",
    "path": "M5 7h22v15H5zM9 11h14v7H9zM9 26h14M11 22v4m10-4v4M12 14h8M16 11v7"
  },
  "electrotherapy": {
    "english": "Electrotherapy Unit",
    "path": "M6 5h20v17H6zM10 8h12v7H10zM17 8l-4 4h4l-2 3M10 22l-3 5h7m8-5 3 5h-7"
  },
  "PCR": {
    "english": "PCR Thermal Cycler",
    "path": "M4 11h24v15H4zM7 11V6h18v5M9 15h14v5H9zM10 23h3m3 0h3m3 0h2"
  },
  "defibr": {
    "english": "Defibrillator",
    "path": "M4 7h24v18H4zM7 10h13v9H7zM9 15h3l2-3 2 6 2-3M23 11l-2 4h4l-2 4M8 25v3m16-3v3"
  },
  "ventilators": {
    "english": "Ventilator",
    "path": "M6 4h20v17H6zM9 7h14v10H9zM11 13q3-7 6 0t5 0M16 21v6M9 27h14M26 13q5 0 3 8"
  },
  "nebulizers": {
    "english": "Nebulizer",
    "path": "M5 18h14v9H5zM9 22h6M19 22q8 0 6-8M21 5l7 3-3 7-6-2zM23 3l5 2"
  },
  "dialysis": {
    "english": "Dialysis Machine",
    "path": "M6 4h20v23H6zM9 7h14v8H9zM10 18h5v6h-5zM19 18h4v6h-4zM6 17q-5 0-3 8M26 18q5 0 3 8"
  },
  "therapy_laser": {
    "english": "Therapeutic Laser",
    "path": "M5 10h15v17H5zM8 13h9v5H8zM20 15q7 0 7-7M23 5h6v4h-6zM24 3l-1-2m5 2 1-2"
  },
  "ecg_monitors": {
    "english": "ECG Monitor",
    "path": "M4 5h24v19H4zM7 8h18v12H7zM9 14h4l2-5 3 9 2-4h3M12 28h8M16 24v4"
  },
  "automatic_pressure": {
    "english": "Digital BP Monitor",
    "path": "M5 8h14v16H5zM8 11h8v7H8zM10 21h4M19 16q6 0 6-6M23 5h6v9h-6z"
  },
  "manual_pressure": {
    "english": "Manual BP Monitor",
    "path": "M15 10a5 5 0 1 0-10 0 5 5 0 0 0 10 0M10 10l2-3M10 15v5q0 4 5 4h4M19 24q0-5 4-5t4 5q0 4-4 4t-4-4M22 4h6v12h-6z"
  },
  "maternal": {
    "english": "Maternal Monitor",
    "path": "M4 6h24v17H4zM7 10h10v9H7zM9 15h2l2-4 2 4M20 10h5m-5 4h5m-5 4h5M12 27h8"
  },
  "neonatal_monitors": {
    "english": "Neonatal Monitor",
    "path": "M5 5h22v15H5zM8 9h16v7H8zM10 13h3l2-3 3 5 3-2M7 24h18v4H7zM11 20v4m10-4v4"
  },
  "fetal_heart_rate": {
    "english": "Fetal Heart Monitor",
    "path": "M5 6h22v18H5zM8 9h16v10H8zM16 17l-5-4q-2-4 2-4l3 2 3-2q4 0 2 4zM10 24v3m12-3v3"
  },
  "portable_glucose": {
    "english": "Portable Glucose Meter",
    "path": "M11 4h11v21H11zM14 7h5v9h-5zM14 20h5M16 25v5M7 11q-5 7 0 7t0-7"
  },
  "contine_glucose": {
    "english": "Continuous Glucose Monitor",
    "path": "M9 6a8 8 0 1 0 0 16 8 8 0 0 0 0-16M9 10v8m-4-4h8M20 7h8v18h-8zM22 12l2-2 2 4M22 21h4M17 10q3 1 3 4"
  },
  "hospital_beds": {
    "english": "Hospital Bed",
    "path": "M3 10v17m26-13v13M3 22h26M3 16h8l4-4 14 6v4M8 27v2m16-2v2"
  },
  "sterilizers": {
    "english": "Sterilizer",
    "path": "M5 5h22v22H5zM15 9a7 7 0 1 0 0 14 7 7 0 0 0 0-14M15 12v8m-4-4h8M24 8h1"
  },
  "medical_trolleys": {
    "english": "Medical Trolley",
    "path": "M6 5h20v20H6zM6 11h20M6 18h20M12 8h8m-8 7h8m-8 7h8M9 25v4m14-4v4"
  },
  "resuscitation": {
    "english": "Resuscitator",
    "path": "M5 9h16v17H5zM8 12h10v6H8zM21 14q6 0 6 7h-5M25 21v6M9 22h8"
  },
  "ambu_bags": {
    "english": "Bag-Valve Mask",
    "path": "M10 9q-8 1-8 9t8 9q8-1 8-9t-8-9M18 18h5v-4h5v8h-5v-4M10 9V5h5"
  },
  "cpr": {
    "english": "CPR Device",
    "path": "M5 27h22M7 27V9q9-9 18 0v18M13 8h6v10h-6zM11 18h10v4H11zM9 25h14"
  },
  "catheters": {
    "english": "Cardiac Catheter",
    "path": "M5 26q17 0 17-10T12 6q-5 0-5 5M5 26v-5h4v5M7 11l-4-3m4 3 4-3M22 16h5"
  },
  "stents": {
    "english": "Vascular Stent",
    "path": "M4 10h24v12H4zM4 10l6 12 6-12 6 12 6-12M4 22l6-12 6 12 6-12 6 12M4 10v12m24-12v12"
  },
  "implantable": {
    "english": "Implantable Defibrillator",
    "path": "M5 10q0-5 5-5h11q5 0 5 5v13q0 4-5 4H10q-5 0-5-4zM15 8l-4 8h6l-3 7M20 5q0-4 6-4"
  },
  "eeg_machines": {
    "english": "EEG Machine",
    "path": "M5 7h22v17H5zM8 11h16M8 14l3-3 3 6 3-6 3 4 4-1M8 20h16M7 7V3m6 4V3m6 4V3m6 4V3"
  },
  "tms_machines": {
    "english": "TMS Machine",
    "path": "M6 26h20M16 26V15M16 15l7-8M23 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10M13 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10M8 26v-4h8"
  },
  "external_fixators": {
    "english": "External Fixator",
    "path": "M9 4v24m14-24v24M9 8h14M9 15h14M9 23h14M16 4v24M13 11h6m-6 9h6"
  },
  "prosthetics": {
    "english": "Orthopedic Prosthesis",
    "path": "M13 3h6v9l6 8-3 6h-9l-2-6 2-8zM13 12h6M12 20h13M13 26v3h9"
  },
  "obgyn": {
    "english": "OB/GYN Ultrasound",
    "path": "M4 5h23v16H4zM8 9h15v8H8zM15 11q-4 0-3 4 5 4 7-1 1-3-4-3M15 21v5M9 26h12M27 11q4 2 1 8"
  },
  "fetals": {
    "english": "Fetal Monitoring System",
    "path": "M4 7h24v16H4zM7 10h18v10H7zM8 15h5l2-4 2 7 2-4h4M9 27h14M25 23v4"
  },
  "ear_endoscopes": {
    "english": "Ear Endoscope",
    "path": "M6 7h9v15H6zM8 10h5M15 12l12-7 2 3-14 8M9 22v6m3-6v6"
  },
  "audiometry_equipment": {
    "english": "Audiometry Equipment",
    "path": "M4 14h24v12H4zM8 17h10v5H8zM22 18h3M9 14V7a7 7 0 0 1 14 0v7M6 8h6v5H6zm14 0h6v5h-6z"
  },
  "dental_units": {
    "english": "Dental Unit",
    "path": "M5 26h22M10 26v-5l-4-7 4-3 7 9h10v4H10M25 20V9h-6M19 9l-3-4h7l3 4"
  },
  "panoramic": {
    "english": "Panoramic Dental X-ray",
    "path": "M6 26h20M16 26V5M9 5h14v5H9zM7 10v12h5v-5M25 10v12h-5v-5M12 14q4-3 8 0"
  },
  "dental_lasers": {
    "english": "Dental Laser",
    "path": "M5 8h16v19H5zM8 11h10v7H8zM21 13q8 0 6-7M23 6h6M27 3l2-2M9 23h8"
  },
  "dermatoscopes": {
    "english": "Dermatoscope",
    "path": "M12 27h8V15h-8zM16 3a6 6 0 1 0 0 12 6 6 0 0 0 0-12M16 6a3 3 0 1 0 0 6 3 3 0 0 0 0-6M15 19h2"
  },
  "derma_laser": {
    "english": "Dermatology Laser",
    "path": "M6 5h15v22H6zM9 8h9v8H9zM21 13q7 0 7-7M25 5h5v4h-5zM24 12l-3 3m7-3 2 3M10 23h7"
  },
  "tens_units": {
    "english": "TENS Unit",
    "path": "M8 4h16v20H8zM11 7h10v7H11zM13 11h2l2-3 2 3M12 18h8M11 24v4H5m16-4v4h6"
  },
  "ems_units": {
    "english": "EMS Unit",
    "path": "M7 5h18v18H7zM10 8h12v8H10zM12 13l3-3 2 4 3-3M11 20h10M10 23l-5 6m17-6 5 6"
  },
  "pressure_relief": {
    "english": "Pressure Relief Mattress",
    "path": "M4 12h24v13H4zM4 16h24M8 16v9m4-9v9m4-9v9m4-9v9m4-9v9M4 12l4-6h18l2 6"
  },
  "patient_lifts": {
    "english": "Patient Lift",
    "path": "M5 28h22M9 28V6h13l5 6M9 6l5-3M23 12v5M17 17h12l-3 7h-6zM9 24h9"
  },
  "home_blood": {
    "english": "Home BP Monitor",
    "path": "M4 8h16v18H4zM7 11h10v9H7zM9 23h6M20 15q7 0 6-7M23 4h6v9h-6zM12 11v2"
  },
  "home_glucose": {
    "english": "Home Glucose Meter",
    "path": "M10 5h13v22H10zM13 8h7v9h-7zM14 21h5M16 27v3M6 9q-6 7 0 8t0-8"
  },
  "oxygen": {
    "english": "Oxygen Concentrator",
    "path": "M6 4h20v23H6zM9 7h14v9H9zM10 20h12m-12 3h12M26 12q6 0 3 10M10 27v2m12-2v2"
  },
  "pacemaker": {
    "english": "Pacemaker",
    "path": "M16 3l-2 5h4l-2 5 6-7h-4l2-3M5 15q0-4 4-4h14q4 0 4 4v9q0 3-4 3H9q-4 0-4-3zM10 19h3l2-3 3 6 2-3h3M8 12l-4-3"
  },
  "home_respiratory_equipment": {
    "english": "Home Respiratory Equipment",
    "path": "M4 6h9v16H4zM7 9h3v5H7zM5 22h7M18 5h9v11h-9zM20 8h5v5h-5zM22 16v4q0 4-4 4h-2M18 24h-3m10-2v5m-5-1h5"
  }
};
