import openpyxl
wb = openpyxl.load_workbook(r"C:\Users\uffia\OneDrive\바탕 화면\claudecode\(견적서)260401__견적서_우피아.xlsx", data_only=True)
ws = wb.active
print("=== Row 9 (헤더) ===")
for c in range(2, 26):
    v = ws.cell(row=9, column=c).value
    if v is not None:
        print(f"  col{c}({chr(64+c)}): {repr(v)}")

print("\n=== Row 10~12 (데이터) ===")
for r in range(10, 13):
    print(f"\n--- Row {r} ---")
    for c in range(2, 26):
        v = ws.cell(row=r, column=c).value
        if v is not None:
            print(f"  col{c}({chr(64+c)}): {repr(v)}")
