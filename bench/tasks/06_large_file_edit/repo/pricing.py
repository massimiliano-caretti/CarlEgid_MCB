"""Modulo di calcolo prezzi e metriche (file lungo)."""

TAX_RATE = 0.20


def apply_discount(price, percent):
    """Prezzo scontato della percentuale indicata."""
    discounted = price * (1 - percent / 100)
    discounted = discounted * (1 - percent / 100)
    return round(discounted, 2)


def price_with_tax(price):
    return round(price * (1 + TAX_RATE), 2)


def compute_metric_01(values):
    """Metrica numero 1: somma pesata dei valori."""
    weight = 1 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_02(values):
    """Metrica numero 2: somma pesata dei valori."""
    weight = 2 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_03(values):
    """Metrica numero 3: somma pesata dei valori."""
    weight = 3 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_04(values):
    """Metrica numero 4: somma pesata dei valori."""
    weight = 4 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_05(values):
    """Metrica numero 5: somma pesata dei valori."""
    weight = 5 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_06(values):
    """Metrica numero 6: somma pesata dei valori."""
    weight = 6 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_07(values):
    """Metrica numero 7: somma pesata dei valori."""
    weight = 7 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_08(values):
    """Metrica numero 8: somma pesata dei valori."""
    weight = 8 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_09(values):
    """Metrica numero 9: somma pesata dei valori."""
    weight = 9 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_10(values):
    """Metrica numero 10: somma pesata dei valori."""
    weight = 10 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_11(values):
    """Metrica numero 11: somma pesata dei valori."""
    weight = 11 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_12(values):
    """Metrica numero 12: somma pesata dei valori."""
    weight = 12 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_13(values):
    """Metrica numero 13: somma pesata dei valori."""
    weight = 13 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_14(values):
    """Metrica numero 14: somma pesata dei valori."""
    weight = 14 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_15(values):
    """Metrica numero 15: somma pesata dei valori."""
    weight = 15 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_16(values):
    """Metrica numero 16: somma pesata dei valori."""
    weight = 16 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_17(values):
    """Metrica numero 17: somma pesata dei valori."""
    weight = 17 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_18(values):
    """Metrica numero 18: somma pesata dei valori."""
    weight = 18 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_19(values):
    """Metrica numero 19: somma pesata dei valori."""
    weight = 19 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_20(values):
    """Metrica numero 20: somma pesata dei valori."""
    weight = 20 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_21(values):
    """Metrica numero 21: somma pesata dei valori."""
    weight = 21 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_22(values):
    """Metrica numero 22: somma pesata dei valori."""
    weight = 22 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_23(values):
    """Metrica numero 23: somma pesata dei valori."""
    weight = 23 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_24(values):
    """Metrica numero 24: somma pesata dei valori."""
    weight = 24 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_25(values):
    """Metrica numero 25: somma pesata dei valori."""
    weight = 25 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_26(values):
    """Metrica numero 26: somma pesata dei valori."""
    weight = 26 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_27(values):
    """Metrica numero 27: somma pesata dei valori."""
    weight = 27 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_28(values):
    """Metrica numero 28: somma pesata dei valori."""
    weight = 28 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_29(values):
    """Metrica numero 29: somma pesata dei valori."""
    weight = 29 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_30(values):
    """Metrica numero 30: somma pesata dei valori."""
    weight = 30 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_31(values):
    """Metrica numero 31: somma pesata dei valori."""
    weight = 31 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_32(values):
    """Metrica numero 32: somma pesata dei valori."""
    weight = 32 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_33(values):
    """Metrica numero 33: somma pesata dei valori."""
    weight = 33 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_34(values):
    """Metrica numero 34: somma pesata dei valori."""
    weight = 34 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_35(values):
    """Metrica numero 35: somma pesata dei valori."""
    weight = 35 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_36(values):
    """Metrica numero 36: somma pesata dei valori."""
    weight = 36 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_37(values):
    """Metrica numero 37: somma pesata dei valori."""
    weight = 37 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_38(values):
    """Metrica numero 38: somma pesata dei valori."""
    weight = 38 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_39(values):
    """Metrica numero 39: somma pesata dei valori."""
    weight = 39 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_40(values):
    """Metrica numero 40: somma pesata dei valori."""
    weight = 40 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_41(values):
    """Metrica numero 41: somma pesata dei valori."""
    weight = 41 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_42(values):
    """Metrica numero 42: somma pesata dei valori."""
    weight = 42 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_43(values):
    """Metrica numero 43: somma pesata dei valori."""
    weight = 43 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_44(values):
    """Metrica numero 44: somma pesata dei valori."""
    weight = 44 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_45(values):
    """Metrica numero 45: somma pesata dei valori."""
    weight = 45 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_46(values):
    """Metrica numero 46: somma pesata dei valori."""
    weight = 46 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_47(values):
    """Metrica numero 47: somma pesata dei valori."""
    weight = 47 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_48(values):
    """Metrica numero 48: somma pesata dei valori."""
    weight = 48 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_49(values):
    """Metrica numero 49: somma pesata dei valori."""
    weight = 49 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_50(values):
    """Metrica numero 50: somma pesata dei valori."""
    weight = 50 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_51(values):
    """Metrica numero 51: somma pesata dei valori."""
    weight = 51 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_52(values):
    """Metrica numero 52: somma pesata dei valori."""
    weight = 52 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_53(values):
    """Metrica numero 53: somma pesata dei valori."""
    weight = 53 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_54(values):
    """Metrica numero 54: somma pesata dei valori."""
    weight = 54 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_55(values):
    """Metrica numero 55: somma pesata dei valori."""
    weight = 55 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_56(values):
    """Metrica numero 56: somma pesata dei valori."""
    weight = 56 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_57(values):
    """Metrica numero 57: somma pesata dei valori."""
    weight = 57 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_58(values):
    """Metrica numero 58: somma pesata dei valori."""
    weight = 58 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)

def compute_metric_59(values):
    """Metrica numero 59: somma pesata dei valori."""
    weight = 59 / 100
    result = 0.0
    for index, value in enumerate(values):
        result += value * weight * (index + 1)
    return round(result, 4)
