"""Skill dictionary + extraction. Extend SKILLS to cover your hiring domains."""
import re

# canonical name -> aliases (lowercase). Canonical name is also matched.
SKILLS = {
    # Languages
    "Python": [], "Java": ["core java"], "JavaScript": ["js", "ecmascript"], "TypeScript": [],
    "C++": ["cpp"], "C#": ["c sharp", "csharp"], "Golang": ["go lang", "go language"], "Rust": [], "Ruby": [], "PHP": [],
    "Kotlin": [], "Swift": [], "Scala": [], "Dart": [], "Perl": [], "R Programming": ["r language"],
    "MATLAB": [], "Shell Scripting": ["bash", "shell script", "powershell"], "SQL": ["t-sql", "pl/sql", "plsql"],
    "COBOL": [], "ABAP": [],
    # Web / frameworks
    "React": ["react.js", "reactjs"], "Angular": ["angularjs", "angular.js"], "Vue.js": ["vue", "vuejs"],
    "Next.js": ["nextjs"], "Node.js": ["node", "nodejs"], "Express.js": ["expressjs"],
    "Django": [], "Flask": [], "FastAPI": [], "Spring Boot": ["spring", "springboot"], "Hibernate": [],
    ".NET": ["dotnet", "asp.net", ".net core", "dot net"], "Laravel": [], "Ruby on Rails": ["rails"],
    "HTML": ["html5"], "CSS": ["css3", "sass", "scss"], "Tailwind CSS": ["tailwind"], "Bootstrap": [],
    "jQuery": [], "Redux": [], "GraphQL": [], "REST API": ["restful", "rest apis", "web services"],
    "Microservices": ["microservice"], "React Native": [], "Flutter": [], "Android": [], "iOS": [],
    # Data / AI
    "Machine Learning": ["ml"], "Deep Learning": [], "NLP": ["natural language processing"],
    "Computer Vision": ["opencv"], "Generative AI": ["genai", "gen ai", "llm", "llms", "large language models"],
    "TensorFlow": [], "PyTorch": [], "Keras": [], "scikit-learn": ["sklearn"], "Pandas": [], "NumPy": [],
    "Spark": ["apache spark", "pyspark"], "Hadoop": [], "Kafka": ["apache kafka"], "Airflow": ["apache airflow"],
    "Databricks": [], "Snowflake": [], "Data Engineering": ["etl", "data pipelines"], "Power BI": ["powerbi"],
    "Tableau": [], "MS Excel": ["advanced excel", "microsoft excel"], "Data Analysis": ["data analytics"],
    "Statistics": [], "LangChain": [],
    # Databases
    "MySQL": [], "PostgreSQL": ["postgres"], "Oracle": ["oracle db"], "SQL Server": ["mssql", "ms sql"],
    "MongoDB": ["mongo"], "Redis": [], "Cassandra": [], "Elasticsearch": ["elastic search"], "DynamoDB": [],
    # Cloud / DevOps
    "AWS": ["amazon web services"], "Azure": ["microsoft azure"], "GCP": ["google cloud", "google cloud platform"],
    "Docker": [], "Kubernetes": ["k8s"], "Terraform": [], "Ansible": [], "Jenkins": [], "CI/CD": ["ci cd", "cicd"],
    "Git": ["github", "gitlab", "bitbucket"], "Linux": ["unix"], "DevOps": [], "Prometheus": [], "Grafana": [],
    # Testing
    "Selenium": [], "Cypress": [], "Playwright": [], "JUnit": [], "PyTest": [], "Manual Testing": [],
    "Automation Testing": ["test automation"], "Performance Testing": ["jmeter", "loadrunner"],
    # Enterprise / other tech
    "SAP": ["sap hana", "sap fico", "sap mm", "sap sd"], "Salesforce": ["sfdc"], "ServiceNow": [],
    "Cybersecurity": ["information security", "infosec"], "Networking": ["ccna", "tcp/ip"],
    "Agile": ["scrum"], "JIRA": [], "System Design": [],
    # Non-tech
    "Project Management": ["pmp"], "Product Management": [], "Business Analysis": ["business analyst"],
    "Recruitment": ["talent acquisition", "sourcing"], "Sales": ["b2b sales", "inside sales"],
    "Digital Marketing": ["seo", "sem", "social media marketing"], "Accounting": ["tally", "gst"],
    "Communication": ["communication skills"], "Leadership": ["team lead", "people management"],
    "Customer Support": ["customer service"], "UI/UX Design": ["ui/ux", "ux design", "ui design", "figma"],
}

_ALIAS_TO_CANON = {}
for canon, aliases in SKILLS.items():
    _ALIAS_TO_CANON[canon.lower()] = canon
    for a in aliases:
        _ALIAS_TO_CANON[a.lower()] = canon

# Longest aliases first so "react native" wins over "react" positions (both still recorded).
_PATTERNS = [
    (re.compile(r"(?<![A-Za-z0-9+#])" + re.escape(alias) + r"(?![A-Za-z0-9+#])", re.IGNORECASE), canon)
    for alias, canon in sorted(_ALIAS_TO_CANON.items(), key=lambda kv: -len(kv[0]))
]


def normalize_skill(skill: str) -> str:
    s = (skill or "").strip()
    return _ALIAS_TO_CANON.get(s.lower(), s)


def normalize_list(skills) -> list:
    seen, out = set(), []
    for s in skills:
        n = normalize_skill(s)
        if n and n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)
    return out


def extract_skills(text: str) -> list:
    if not text:
        return []
    found = []
    for pattern, canon in _PATTERNS:
        if canon not in found and pattern.search(text):
            found.append(canon)
    return found
