use skyfall_privacy::firewall::*;
#[test]
fn deny_and_regions() {
    let p = Policy::parse("10,20,30,40", "Vault.exe,chat", "1").unwrap();
    assert!(p.deny("VAULT") && p.deny("Chat.exe"));
    assert_eq!(p.mapped([0., 0., 100., 100.], [200, 200]), vec![[20, 40, 60, 80]]);
    for bad in ["-1,0,0,4", "a", "1,1,-5,3"] {
        assert!(Policy::parse(bad, "", "").is_err())
    }
}
#[test]
fn detection() {
    for s in ["Bearer fake", "ghp_example", "sk-example", "AIzaexample"] {
        assert!(sensitive(s))
    }
    assert!(!sensitive("Select a file"));
    let p = Policy::parse("", "", "1").unwrap();
    assert!(p.scan_text("4532-0151-1283-0366"));
    assert!(!sensitive_with("4532-0151-1283-0366", false));
}
