import json, getpass
c = json.load(open("server_config.json", encoding="utf-8"))
a = c["appwrite"]
a["endpoint"] = input("API Endpoint (ends with /v1): ").strip().rstrip("/")
a["project"] = input("Project ID: ").strip()
a["bucket"] = input("Bucket ID: ").strip()
a["key"] = "".join(getpass.getpass("pm API key (hidden): ").split())
json.dump(c, open("server_config.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("saved | key length:", len(a["key"]))
