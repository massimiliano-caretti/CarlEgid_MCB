use wordfreq::report::top;
use wordfreq::text::words;

#[test]
fn hidden_regression_edges() {
    assert!(top("", 3).is_empty());
    assert!(top("a b", 0).is_empty());
    assert_eq!(words("one two"), vec!["one", "two"]);
    assert_eq!(top("q q q", 5), vec![("q".to_string(), 3)]);
}
