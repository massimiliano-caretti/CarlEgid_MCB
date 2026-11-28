use roman::{format, parse};

#[test]
fn hidden_subtractive_pairs() {
    assert_eq!(parse("IV"), Some(4));
    assert_eq!(parse("XIV"), Some(14));
    assert_eq!(parse("mcmxciv"), Some(1994));
    assert_eq!(parse("XC"), Some(90));
    assert_eq!(parse("CDXLIV"), Some(444));
}

#[test]
fn hidden_round_trip() {
    for number in 1..=3999u32 {
        let text = format(number).expect("in range");
        assert_eq!(parse(&text), Some(number), "{}", text);
    }
}
