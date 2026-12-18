# 🐝 BudgetBee – Personalized Finance Tracker

**Track Smarter. Save Better. Build Financial Freedom.**

BudgetBee is an AI-powered personal finance management web application developed using Django. It helps users manage income, expenses, transactions, budgets, receipts, and savings while providing personalized financial insights through an intelligent chatbot named **Cashly**.

Cashly combines OpenRouter-powered AI response generation, Retrieval-Augmented Generation (RAG), and real financial data retrieved from the application's database to deliver relevant financial assistance.

---

## ✨ Key Features

### 💰 Personal Finance Management
- Add, edit, view, and delete income and expense transactions.
- Organize transactions using customizable categories.
- Track payment methods such as Cash, UPI, Card, and Bank Transfer.
- View transaction history with filtering options.
- Monitor available balance and financial activity.

### 🤖 Cashly – AI Financial Assistant
- AI-powered conversational chatbot integrated with OpenRouter.
- Understands natural-language financial questions.
- Answers questions using actual user transaction records.
- Provides personalized spending analysis and savings recommendations.
- Supports financial queries, transaction-related questions, and receipt retrieval.
- Maintains conversational context while allowing users to switch topics.
- Uses RAG to retrieve relevant financial knowledge.

### 📊 Financial Analytics
- Monthly income and expense summaries.
- Category-wise spending analysis.
- Payment-method analysis.
- Balance and savings insights.
- Spending trends and visual reports.
- Personalized recommendations to improve financial habits.

### 🧾 Receipt Management
- Upload and manage financial receipts.
- Support for PDF and image-based bills.
- Retrieve previously uploaded receipts.
- Associate receipts with relevant financial records.
- Use OCR capabilities to extract information from supported documents.

### 🎯 Budgeting and Savings
- Manage budgets and monitor spending.
- Track savings goals.
- Identify spending patterns.
- Receive recommendations to reduce unnecessary expenditure.

### 🔐 User Management
- Secure user authentication.
- Individual financial records for each user.
- User-specific transaction and receipt management.

---

## 🧠 AI Architecture

BudgetBee combines AI-generated responses with database-grounded financial information.

### 1. OpenRouter API
OpenRouter is integrated to generate Cashly's natural-language responses.

- Understands user questions.
- Generates conversational answers.
- Produces financial explanations and personalized recommendations.
- Uses verified financial information provided by the Django backend.

### 2. Retrieval-Augmented Generation (RAG)
RAG retrieves relevant financial knowledge to support Cashly's answers.

- Retrieves relevant information from the knowledge base.
- Supplies contextual information to the AI model.
- Improves the relevance of financial explanations.

### 3. ChromaDB
ChromaDB is used as the vector database for storing and retrieving relevant knowledge through semantic similarity search.

### 4. Django ORM and SQLite
The application's SQLite database stores actual financial records.

- Django ORM retrieves user transactions and receipts.
- Financial calculations use actual database values.
- Cashly uses retrieved information instead of inventing transaction details.

### AI Response Workflow

```text
          User Message
               |
               v
       Cashly Chatbot
               |
               v
        OpenRouter API
      (AI Understanding)
               |
               v
      Django Backend
       /           \
      v             v
 SQLite Database   ChromaDB
(Financial Data)  (RAG Knowledge)
      \             /
       v           v
       Verified Context
               |
               v
        OpenRouter API
       (Response Generation)
               |
               v
       Cashly AI Response
```

---

## 🛠️ Technology Stack

| Category | Technologies |
|---|---|
| Programming Language | Python 3.12 |
| Backend | Django 5.x |
| Frontend | HTML5, CSS3, JavaScript |
| UI Framework | Bootstrap 5 |
| Database | SQLite |
| Database Access | Django ORM |
| AI Integration | OpenRouter API |
| RAG | Retrieval-Augmented Generation |
| Vector Database | ChromaDB |
| Embeddings | Sentence Transformers |
| Data Processing | Pandas, NumPy |
| Data Visualization | Chart.js |
| Machine Learning | Scikit-learn |
| Deep Learning | TensorFlow / Keras |
| Receipt Processing | Tesseract OCR, PyMuPDF |
| Development Environment | Visual Studio Code |

---

## ⚙️ Installation and Setup

### Prerequisites

- Python 3.12
- Git
- Visual Studio Code
- OpenRouter API key

### 1. Clone the Repository

```bash
git clone YOUR_GITHUB_REPOSITORY_URL
cd PersonalizedMoneyTracker
```

### 2. Create a Virtual Environment

```bash
python -m venv venv
```

Activate it:

**Windows**
```bash
venv\Scripts\activate
```

**Linux / macOS**
```bash
source venv/bin/activate
```

### 3. Install Dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure Environment Variables

Create a `.env` file in the project root directory.

```env
SECRET_KEY=your_django_secret_key
DEBUG=True
OPENROUTER_API_KEY=your_openrouter_api_key
```

Configure the OpenRouter model according to the model supported by your application.

**Important:** Never upload your actual `.env` file or API key to GitHub.

### 5. Apply Database Migrations

```bash
python manage.py makemigrations
python manage.py migrate
```

### 6. Create an Administrator Account

```bash
python manage.py createsuperuser
```

### 7. Start the Development Server

```bash
python manage.py runserver
```

Open the application:

```text
http://127.0.0.1:8000/
```

---

## 🔑 OpenRouter Configuration

BudgetBee uses OpenRouter for AI-powered chatbot response generation.

1. Create an account at [OpenRouter](https://openrouter.ai/).
2. Generate an API key.
3. Add the key to your local `.env` file.
4. Configure an available model in the Django backend.
5. Restart the Django server.

The API key must remain on the backend and must never be exposed in frontend JavaScript.

---

## 📁 Project Structure

```text
BudgetBee/
│
├── tracker/
│   ├── migrations/
│   ├── models.py
│   ├── views.py
│   ├── urls.py
│   └── ...
│
├── templates/
│   ├── base.html
│   └── tracker/
│
├── static/
│   ├── css/
│   ├── js/
│   └── images/
│
├── media/
│
├── manage.py
├── requirements.txt
├── .env.example
├── .gitignore
└── README.md
```

*The structure above is a representative overview. Adjust it to match the actual repository.*

---

## 🔮 Future Enhancements

- Automated recurring transaction management.
- Smart bill due-date reminders.
- Improved receipt OCR and automatic transaction extraction.
- Monthly financial report generation in PDF and CSV.
- Advanced savings goal predictions.
- Intelligent budget alerts.
- Enhanced financial forecasting and anomaly detection.
- Progressive Web App (PWA) support.
- Additional account security features.

---

## 🎯 Project Objective

The primary objective of BudgetBee is to make personal financial management easier, smarter, and more accessible.

By combining traditional expense tracking with AI-powered financial assistance, BudgetBee helps users understand their spending habits, make informed financial decisions, and develop better savings practices.

---

## 👩‍💻 Developer

**Arathi S B**

Artificial Intelligence and Data Science Student

- GitHub: [ara-578](https://github.com/ara-578)

---

## 📜 License

This project is developed for educational and academic purposes.
