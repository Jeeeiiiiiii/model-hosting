"""Two example applicants for smoke tests: one behind on payments, one paying in full."""

LATE = {
    "LIMIT_BAL": 50000, "EDUCATION": 2, "PAY_0": 2, "PAY_2": 2, "PAY_3": 0, "PAY_4": 0, "PAY_5": 0, "PAY_6": 0,
    "BILL_AMT1": 48000, "BILL_AMT2": 47000, "BILL_AMT3": 46000, "BILL_AMT4": 45000, "BILL_AMT5": 44000,
    "BILL_AMT6": 43000, "PAY_AMT1": 0, "PAY_AMT2": 1500, "PAY_AMT3": 1500, "PAY_AMT4": 1500, "PAY_AMT5": 1500,
    "PAY_AMT6": 1500,
}
ON_TIME = {**LATE, "PAY_0": -1, "PAY_2": -1, "BILL_AMT1": 2000, "PAY_AMT1": 2000}
