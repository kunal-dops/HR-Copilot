import os
import pypdf

docs_dir = r"C:\Users\Kunal\.gemini\antigravity\scratch\amrita-ai-hr-copilot\docs"
pdf_files = ["leave_policy.pdf", "faculty_policy.pdf", "laptop_policy.pdf"]

for pdf_file in pdf_files:
    pdf_path = os.path.join(docs_dir, pdf_file)
    txt_path = pdf_path.replace(".pdf", ".txt")
    print(f"Extracting {pdf_path} -> {txt_path}")
    
    if not os.path.exists(pdf_path):
        print(f"Error: {pdf_path} does not exist.")
        continue
        
    try:
        reader = pypdf.PdfReader(pdf_path)
        text = ""
        for i, page in enumerate(reader.pages):
            text += f"--- PAGE {i+1} ---\n"
            page_text = page.extract_text()
            if page_text:
                text += page_text + "\n"
        
        with open(txt_path, "w", encoding="utf-8") as f:
            f.write(text)
        print("Success!")
    except Exception as e:
        print(f"Failed: {e}")
