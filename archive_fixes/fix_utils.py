import re

with open('utils.py', 'r') as f:
    content = f.read()

old_func = """def is_correct_problem_answer(problem: Dict[str, Any], submitted: str) -> bool:
    \"\"\"Check if a submitted answer is correct for a given problem.\"\"\"
    if problem.get("problem_type", "subjective") == "numerical":
        try:
            numeric = float(submitted.strip().replace(",", ""))
        except ValueError:
            return False
        answer, tolerance = problem.get("numeric_answer"), problem.get("numeric_tolerance")
        return answer is not None and tolerance is not None and abs(numeric - float(answer)) <= float(tolerance)
    if problem.get("problem_type") == "mcq":
        return submitted.strip().upper() == (problem.get("correct_option") or "").upper()
    return normalize_answer(submitted) == normalize_answer(problem["answer_latex"])"""

new_func = """def is_correct_problem_answer(problem: Dict[str, Any], submitted: str) -> bool:
    \"\"\"Check if a submitted answer is correct for a given problem.\"\"\"
    if problem.get("problem_type", "subjective") == "numerical":
        # Check tolerance based numerical (if correctly configured)
        try:
            numeric = float(submitted.strip().replace(",", ""))
        except ValueError:
            # Fall back to text matching below if they typed text for a numerical problem somehow
            pass
        else:
            answer, tolerance = problem.get("numeric_answer"), problem.get("numeric_tolerance")
            if answer is not None and tolerance is not None:
                return abs(numeric - float(answer)) <= float(tolerance)

    if problem.get("problem_type") == "mcq":
        return submitted.strip().upper() == (problem.get("correct_option") or "").upper()
        
    norm_sub = normalize_answer(submitted)
    norm_ans = normalize_answer(problem["answer_latex"])
    
    if norm_sub == norm_ans:
        return True
        
    # If adding units is not a must (e.g. 120m vs 120)
    # If the answer contains numbers, let's see if stripping letters from both makes them equal
    if any(c.isdigit() for c in norm_ans) and any(c.isdigit() for c in norm_sub):
        sub_no_letters = re.sub(r'[a-zA-Z]', '', norm_sub)
        ans_no_letters = re.sub(r'[a-zA-Z]', '', norm_ans)
        # Only allow it if the user just provided numbers (omitted units) or they match exactly ignoring letters
        if sub_no_letters == ans_no_letters and norm_sub == sub_no_letters:
            return True
            
    return False"""

content = content.replace(old_func, new_func)

with open('utils.py', 'w') as f:
    f.write(content)

print("Updated utils.py")
