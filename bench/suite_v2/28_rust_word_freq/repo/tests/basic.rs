use wordfreq::report::top;
use wordfreq::text::words;

#[test]
fn splits_on_whitespace() {
    assert_eq!(words("a b  c"), vec!["a", "b", "c"]);
}

#[test]
fn most_frequent_first() {
    assert_eq!(top("x x y", 1), vec![("x".to_string(), 2)]);
}
