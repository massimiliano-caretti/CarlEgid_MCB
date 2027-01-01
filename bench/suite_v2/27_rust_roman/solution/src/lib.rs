//! Roman numerals: conversion from and to integers (1..=3999).

/// Value of one Roman digit.
fn digit(c: char) -> Option<u32> {
    match c {
        'I' => Some(1),
        'V' => Some(5),
        'X' => Some(10),
        'L' => Some(50),
        'C' => Some(100),
        'D' => Some(500),
        'M' => Some(1000),
        _ => None,
    }
}

/// Parses a Roman numeral ("XIV" -> 14). Lower case is accepted; None for invalid input.
pub fn parse(text: &str) -> Option<u32> {
    let upper = text.trim().to_uppercase();
    if upper.is_empty() {
        return None;
    }
    let values = upper.chars().map(digit).collect::<Option<Vec<u32>>>()?;
    let mut total: i64 = 0;
    for (index, value) in values.iter().enumerate() {
        let value = i64::from(*value);
        match values.get(index + 1) {
            Some(next) if i64::from(*next) > value => total -= value,
            _ => total += value,
        }
    }
    u32::try_from(total).ok().filter(|number| *number > 0)
}

/// Writes a number as a Roman numeral; None outside 1..=3999.
pub fn format(mut number: u32) -> Option<String> {
    if number == 0 || number > 3999 {
        return None;
    }
    const TABLE: [(u32, &str); 13] = [
        (1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"),
        (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"),
    ];
    let mut out = String::new();
    for (value, letters) in TABLE {
        while number >= value {
            out.push_str(letters);
            number -= value;
        }
    }
    Some(out)
}
