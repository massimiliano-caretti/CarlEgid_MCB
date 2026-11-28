use roman::{format, parse};

#[test]
fn parses_additive_numerals() {
    assert_eq!(parse("III"), Some(3));
    assert_eq!(parse("xvi"), Some(16));
    assert_eq!(parse("MDCLXVI"), Some(1666));
    assert_eq!(parse(""), None);
    assert_eq!(parse("ABC"), None);
}

#[test]
fn formats_numbers() {
    assert_eq!(format(14).as_deref(), Some("XIV"));
    assert_eq!(format(1994).as_deref(), Some("MCMXCIV"));
    assert_eq!(format(0), None);
    assert_eq!(format(4000), None);
}
