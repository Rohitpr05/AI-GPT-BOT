import sys
import warnings
import logging
import re
import fitz  # PyMuPDF
from flask import Flask, request, jsonify
from flask_cors import CORS
from langchain_openai import ChatOpenAI
from pymongo import MongoClient
from datetime import datetime
from langchain.agents import Tool, initialize_agent
from langchain.agents import AgentType
from langchain.tools import DuckDuckGoSearchRun
from langchain_community.tools import WikipediaQueryRun
from langchain_community.utilities import WikipediaAPIWrapper
import pytz
from bson import ObjectId

# === Configuration ===
warnings.filterwarnings("ignore")
logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("pymongo").setLevel(logging.WARNING)

# === MongoDB Setup ===
MONGODB_URI = "mongodb://localhost:27017/"
DB_NAME = "pdf_chat_analyzer"
loaded_pdfs = []  # Global variable to store PDFs loaded from MongoDB

def get_mongo_client():
    try:
        client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
        client.server_info()
        logging.info("MongoDB connected successfully.")
        return client
    except Exception as e:
        logging.error(f"Failed to connect to MongoDB: {e}")
        return None

mongo_client = get_mongo_client()
db = mongo_client[DB_NAME] if mongo_client is not None else None
pdfs_collection = db["processed_pdfs"] if db is not None else None
chat_interactions = db["chat_interactions"] if db is not None else None  

# Load PDFs from MongoDB into memory at startup
if pdfs_collection is not None:
    try:
        loaded_pdfs = list(pdfs_collection.find())
        logging.info(f"Loaded {len(loaded_pdfs)} PDFs from MongoDB.")
    except Exception as e:
        logging.error(f"Error loading PDFs from MongoDB: {e}")

# === LLM Setup ===
llm = ChatOpenAI(
    model="mistralai/mistral-7b-instruct",
    openai_api_base="https://openrouter.ai/api/v1",
    openai_api_key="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",
    temperature=0,
    max_tokens=1024,
    model_kwargs={
        "system_message": "You are a helpful assistant. Provide concise, accurate answers. When using tools, format the output cleanly."
    }
)


# Set up a more powerful model for agent execution to reduce raw action leakage
agent_llm = ChatOpenAI(
    model="mistralai/mistral-7b-instruct",
    openai_api_base="https://openrouter.ai/api/v1",
    openai_api_key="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",
    temperature=0.5,  # Lower temperature for more controlled outputs
    max_tokens=2048   # Higher token limit for more complete responses
)

# === Tools ===
def get_current_datetime():
    """Returns properly formatted current datetime"""
    return datetime.now(pytz.utc).strftime("%A, %B %d, %Y at %I:%M %p %Z")

def get_wikipedia_summary(query: str) -> str:
    """Get a clean summary from Wikipedia"""
    try:
        # First try direct call to wiki wrapper
        wiki = WikipediaAPIWrapper(top_k_results=1, doc_content_chars_max=2000)
        wiki_tool = WikipediaQueryRun(api_wrapper=wiki)
        result = wiki_tool.run(query)
        
        # If we get a JSON response, extract useful content or try backup approach
        if result and (result.startswith('{') or '{ "action":' in result):
            # Try backup approach with a direct call to the LLM
            prompt = f"""
            Please provide factual information about: {query}
            
            Focus on key facts, history, and significance. Keep your response concise but informative.
            If this is a person, include their background, achievements, and notable aspects of their life.
            If this is a concept or event, explain what it is and why it's important.
            
            Format as a clean paragraph without mentioning that you're providing information or where it came from.
            """
            return llm.invoke(prompt).content
        
        # Properly format the result
        if result and len(result) > 0:
            # Clean up the result
            if "Page: " in result and "Summary: " in result:
                # Extract just the summary
                result = result.split("Summary: ")[1] if len(result.split("Summary: ")) > 1 else result
            
            # Remove any remaining artifacts
            result = re.sub(r'Page:.*?\n', '', result)
            
            return result.strip()
        
        return f"I couldn't find specific information about {query}."
    except Exception as e:
        logging.error(f"Wikipedia query error: {e}")
        # Fall back to general knowledge
        prompt = f"Provide a brief factual overview of {query} in a single paragraph."
        return llm.invoke(prompt).content

def web_search_tool(query: str) -> str:
    """Get clean web search results"""
    try:
        search = DuckDuckGoSearchRun()
        results = search.run(query)
        
        # Check if we got a malformed response
        if '{ "action":' in results or results.strip().startswith('{'):
            # Try a simpler fallback with a direct prompt to the LLM
            prompt = f"""
            For the query: "{query}"
            
            Please provide the most up-to-date information you have available.
            Focus on relevant facts and recent developments.
            Keep your response conversational and informative.
            """
            return llm.invoke(prompt).content
        
        # Clean up the results
        clean_results = results.strip()
        # Remove any tool-specific formatting that might be leaking through
        clean_results = re.sub(r'^\s*\{.*\}\s*', '', clean_results, flags=re.DOTALL)
        
        # If we have a long result, format it nicely
        if len(clean_results) > 500:
            prompt = f"""
            Based on search results about "{query}", please create a concise and readable summary
            of the key information, formatted as a natural response:
            
            {clean_results[:2000]}
            """
            return llm.invoke(prompt).content
        
        return clean_results
    except Exception as e:
        logging.error(f"Web search error: {e}")
        # Fallback to general knowledge
        prompt = f"""
        Please provide the most relevant information you know about: "{query}"
        Focus on being factual and concise. If this is about a current event and you're not sure
        about recent developments, acknowledge this limitation.
        """
        return llm.invoke(prompt).content

def pdf_query(query: str) -> str:
    """Tool for answering questions about uploaded PDF content"""
    if not loaded_pdfs:
        return "No PDFs have been uploaded yet."
    
    # Extract content from all loaded PDFs
    context = "\n\n".join(doc.get("content", "") for doc in loaded_pdfs if doc.get("content"))
    
    # Improved prompt to check if the information exists in the PDF
    prompt = f"""
    You are analyzing PDF content to answer a question. First determine if the information needed to answer the question exists in the PDF content.
    
    PDF Content:
    {context}
    
    Question: {query}
    
    If the information needed to answer the question exists in the PDF content:
    1. Provide a direct answer based only on the PDF content
    2. Don't add any information not present in the PDF
    
    If the information needed is NOT in the PDF content:
    Simply state: "The PDF content does not contain information about '{query}'."
    
    Do not make up information that's not in the PDF.
    """
    
    response = llm.invoke(prompt).content
    return response

# Define available tools
tools = [
    Tool(
        name="current_time",
        func=lambda _: get_current_datetime(),
        description="Returns the current date and time. Only use this for date/time related questions."
    ),
    Tool(
        name="pdf_query",
        func=pdf_query,
        description="Useful for answering questions about uploaded PDF documents. Only use this when specifically asked about document content."
    ),
    Tool(
        name="wikipedia",
        func=get_wikipedia_summary,
        description="Useful for answering general knowledge questions about people, places, events, concepts. Use this for factual information."
    ),
    Tool(
        name="web_search",
        func=web_search_tool,
        description="Useful for answering questions about recent events or specific information not covered by other tools."
    )
]

# === Agent Configuration ===
# Configure the agent with better instructions
agent_prompt = """
You are a helpful, friendly AI assistant. Answer questions directly and concisely.

For general questions, use your own knowledge.
Only use the PDF tool when explicitly asked about document content or PDFs.
Use Wikipedia for factual questions about specific topics, people, places, etc.
Use web search for very recent events or specific information not covered by other tools.

Respond naturally in a conversational manner.
"""

# Initialize the agent with better guidance
agent = initialize_agent(
    tools,
    agent_llm,  # Use the more controlled model
    agent=AgentType.STRUCTURED_CHAT_ZERO_SHOT_REACT_DESCRIPTION,
    verbose=False,
    handle_parsing_errors=True,
    agent_kwargs={
        "prefix": agent_prompt
    }
)

# Define a wrapper to catch and handle any stray action output
def safe_agent_run(query):
    """Safely run the agent and ensure clean output"""
    try:
        # First attempt: direct run
        try:
            result = agent.run(query)
        except Exception as agent_error:
            logging.warning(f"Agent execution error, falling back to manual execution: {agent_error}")
            # If agent fails, try manual tool selection
            result = handle_manual_tool_selection(query)
            return result
        
        # Check for action JSON patterns
        action_pattern = r'(?:Action:|```|\{)\s*(?:\{\s*)?"action":\s*"([^"]+)"(?:,|\s*)\s*"action_input":\s*"([^"]*)"(?:\s*\})?(?:```)?'
        action_match = re.search(action_pattern, result, re.IGNORECASE | re.DOTALL)
        
        if action_match:
            # Found raw action, execute it manually
            tool_name = action_match.group(1)
            tool_input = action_match.group(2).replace('\\"', '"')  # Handle escaped quotes
            
            logging.info(f"Detected raw action output. Tool: {tool_name}, Input: {tool_input}")
            
            # Find and execute the tool
            tool_result = ""
            for tool in tools:
                if tool.name.lower() == tool_name.lower():
                    tool_result = tool.func(tool_input)
                    break
            
            if tool_result:
                # Create a clean response using the tool result
                prompt = f"""
                Based on the query: "{query}"
                
                Here is the information I found: {tool_result}
                
                Please provide a natural, conversational response using this information.
                Do not mention that you used a tool or searched for information.
                Just present the information as if you knew it.
                """
                
                clean_response = llm.invoke(prompt).content
                return clean_response
            else:
                # Fall back to cleaning up the result
                result = re.sub(action_pattern, '', result, flags=re.DOTALL)
        
        # Final cleanup of any remaining artifacts
        result = re.sub(r'Action:\s*.*?(?=\n\n|$)', '', result, flags=re.DOTALL)
        result = re.sub(r'Observation:\s*.*?(?=\n\n|$)', '', result, flags=re.DOTALL)
        result = re.sub(r'Thought:\s*.*?(?=\n\n|$)', '', result, flags=re.DOTALL)
        result = re.sub(r'Final Answer:\s*', '', result, flags=re.DOTALL)
        
        return result.strip()
    except Exception as e:
        logging.error(f"Safe agent execution error: {e}")
        return "I'm having trouble processing that request. Could you try asking in a different way?"

def handle_manual_tool_selection(query):
    """Manually select the most appropriate tool based on the query"""
    query_lower = query.lower()
    
    # Try to determine the best tool for this query
    if any(word in query_lower for word in ['date', 'time', 'today', 'now']):
        return get_current_datetime()
    
    if any(word in query_lower for word in ['pdf', 'document', 'file', 'uploaded']):
        return pdf_query(query)
    
    # Check for entity queries
    entity_patterns = ['who is', 'who was', 'what is', 'tell me about']
    if any(pattern in query_lower for pattern in entity_patterns):
        # Extract the entity
        for pattern in entity_patterns:
            if pattern in query_lower:
                entity = query_lower.split(pattern)[1].strip().rstrip('?')
                if entity:
                    return get_wikipedia_summary(entity)
    
    # Check for current events
    current_event_patterns = ['latest', 'current', 'recent', 'news about', 'going on', 'happening']
    if any(pattern in query_lower for pattern in current_event_patterns):
        return web_search_tool(query)
    
    # If we can't determine a specific tool, use Wikipedia for basic information
    return get_wikipedia_summary(query)

# === Chat History Management ===
def get_user_chats(user_id: str):
    """Get all chat interactions for a specific user."""
    if chat_interactions is None:
        return []
    try:
        chats = list(chat_interactions.find(
            {"metadata.user_id": user_id}
        ).sort("timestamp", -1))
        
        conversations = {}
        for chat in chats:
            conv_id = chat.get("metadata", {}).get("conversation_id", str(chat["timestamp"].date()))
            if conv_id not in conversations:
                conversations[conv_id] = {
                    "_id": conv_id,
                    "user_id": user_id,
                    "title": chat["user_input"][:50] + ("..." if len(chat["user_input"]) > 50 else ""),
                    "messages": [],
                    "updated_at": chat["timestamp"]
                }
            conversations[conv_id]["messages"].append({
                "content": chat["user_input"],
                "role": "user",
                "timestamp": chat["timestamp"]
            })
            if "response" in chat:
                conversations[conv_id]["messages"].append({
                    "content": chat["response"],
                    "role": "assistant",
                    "timestamp": chat["timestamp"]
                })
        
        return sorted(conversations.values(), key=lambda x: x["updated_at"], reverse=True)
    except Exception as e:
        logging.error(f"Error fetching user chats: {e}")
        return []

def create_new_chat_interaction(user_id: str, user_input: str, response: str = None):
    """Create a new chat interaction entry"""
    if chat_interactions is None:
        return None
    try:
        chat_data = {
            "user_input": user_input,
            "response": response,
            "timestamp": datetime.now(pytz.utc),
            "metadata": {
                "user_id": user_id,
                "conversation_id": str(ObjectId())
            }
        }
        result = chat_interactions.insert_one(chat_data)
        return str(result.inserted_id)
    except Exception as e:
        logging.error(f"Error creating new chat interaction: {e}")
        return None

def add_chat_interaction(conversation_id: str, user_id: str, user_input: str, response: str = None):
    """Add to an existing conversation"""
    if chat_interactions is None:
        return False
    try:
        chat_data = {
            "user_input": user_input,
            "response": response,
            "timestamp": datetime.now(pytz.utc),
            "metadata": {
                "user_id": user_id,
                "conversation_id": conversation_id
            }
        }
        result = chat_interactions.insert_one(chat_data)
        return result.acknowledged
    except Exception as e:
        logging.error(f"Error adding chat interaction: {e}")
        return False

# === Improved Chat Handler ===
def handle_chat(user_input, user_id=None, conversation_id=None):
    """Handle chat queries with improved response generation"""
    try:
        # Clean up input
        user_input = user_input.strip()
        
        # Handle empty input
        if not user_input:
            return "I didn't receive any message. How can I help you?"
        
        # Handle simple greetings without using tools
        greetings = ["hi", "hello", "hey", "howdy", "helo"]
        how_are_you = ["how are you", "how're you", "how r u", "how are u", "how r you"]
        
        if user_input.lower() in greetings:
            return "Hello! I'm delighted to connect with you. How can I help you today?"
        
        elif any(phrase in user_input.lower() for phrase in how_are_you):
            return "I'm doing well, thank you! How can I assist you today?"
            
        # Handle date/time queries directly
        date_patterns = [
            r'(current|today\'?s?)\s+date',
            r'(current|today\'?s?)\s+time',
            r'what(\'?s?| is) the date(\s+today)?\??',
            r'what(\'?s?| is) the time(\s+now)?\??',
            r'when(\'?s?| is) (today|now)\??'
        ]
        
        if any(re.search(pattern, user_input, re.IGNORECASE) for pattern in date_patterns):
            current_time = get_current_datetime()
            return f"The current date and time is {current_time}."
        
        # Check if we're explicitly asking about PDFs
        pdf_related_patterns = [
            r'pdf',
            r'document',
            r'uploaded',
            r'file contains',
            r'in the file',
            r'in the document',
            r'resume'
        ]
        
        is_pdf_query = any(re.search(pattern, user_input, re.IGNORECASE) for pattern in pdf_related_patterns)
        
        # Direct PDF query if explicitly requested
        if is_pdf_query and loaded_pdfs:
            return pdf_query(user_input)
        
        # For general knowledge or entity-related questions, try Wikipedia first
        entity_patterns = [
            r'who is',
            r'who was',
            r'what is',
            r'what was',
            r'tell me about',
            r'information about',
            r'describe'
        ]
        
        is_entity_query = any(re.search(f"{pattern}\\s+\\w+", user_input, re.IGNORECASE) for pattern in entity_patterns)
        
        if is_entity_query:
            # Extract the entity
            for pattern in entity_patterns:
                match = re.search(f"{pattern}\\s+(.*?)\\??$", user_input, re.IGNORECASE)
                if match:
                    entity = match.group(1).strip()
                    wiki_response = get_wikipedia_summary(entity)
                    
                    # Check if we got a valid response
                    if not wiki_response.startswith("I couldn't"):
                        return wiki_response
                    # If not, we'll fall back to the agent
                    break
        
        # For everything else, use the safe agent runner
        response = safe_agent_run(user_input)
        
        # Save to chat history
        if user_id:
            if conversation_id:
                add_chat_interaction(conversation_id, user_id, user_input, response)
            else:
                create_new_chat_interaction(user_id, user_input, response)
        
        return response

    except Exception as e:
        logging.error(f"Error in chat handling: {e}")
        error_msg = "I'm sorry, I encountered an issue while processing your request. Could you please try again?"
        if user_id and conversation_id:
            add_chat_interaction(conversation_id, user_id, user_input, error_msg)
        return error_msg

# === Flask API Endpoints ===
app = Flask(__name__)
CORS(app)

@app.route("/chat", methods=["POST"])
def chat_api():
    """Process a chat request and generate a fresh response."""
    data = request.json
    user_input = data.get("message", "").strip()
    user_id = data.get("user_id")
    conversation_id = data.get("conversation_id")
    
    response = handle_chat(user_input, user_id, conversation_id)
    
    return jsonify({
        "response": response,
        "conversation_id": conversation_id,
        "timestamp": datetime.now(pytz.utc).isoformat()
    })

@app.route("/chats/<user_id>", methods=["GET"])
def get_chats(user_id):
    chats = get_user_chats(user_id)
    return jsonify(chats)

@app.route("/upload_pdf", methods=["POST"])
def upload_pdf():
    if 'file' not in request.files:
        return jsonify({"error": "No file part"}), 400
    
    file = request.files['file']
    if file.filename == '':
        return jsonify({"error": "No file selected"}), 400
    
    try:
        # Read PDF content
        pdf_bytes = file.read()
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        content = ""
        
        for page_num in range(len(doc)):
            page = doc.load_page(page_num)
            content += page.get_text()
        
        # Store in MongoDB
        if pdfs_collection is not None:
            pdf_data = {
                "filename": file.filename,
                "content": content,
                "uploaded_at": datetime.now(pytz.utc)
            }
            result = pdfs_collection.insert_one(pdf_data)
            
            # Add to loaded_pdfs for immediate use
            pdf_data["_id"] = result.inserted_id
            loaded_pdfs.append(pdf_data)
            
            return jsonify({
                "message": "PDF uploaded successfully",
                "id": str(result.inserted_id)
            })
        else:
            return jsonify({"error": "Database not available"}), 500
    
    except Exception as e:
        logging.error(f"Error uploading PDF: {e}")
        return jsonify({"error": str(e)}), 500

@app.route("/")
def home():
    status = "connected" if mongo_client else "disconnected"
    return f"✅ Smart PDF Analyzer API running! MongoDB: {status}"

# === Terminal Chat ===
def terminal_chat():
    """Interactive chat interface for terminal use"""
    print("🤖 Smart PDF Analyzer")
    print(f"MongoDB: {'Connected' if mongo_client else 'Disconnected'}")
    print(f"Current date: {datetime.now().strftime('%A, %B %d, %Y')}")
    print("Ask me anything. Type 'exit' to quit.\n")

    # Generate session ID
    session_id = str(ObjectId())
    print(f"Session ID: {session_id}")
    
    while True:
        try:
            user_input = input("You: ").strip()
            if user_input.lower() in ["exit", "quit", "bye"]:
                break
            
            print("Assistant: ", end="", flush=True)
            
            # Get fresh response
            response = handle_chat(user_input, user_id=session_id)
            
            print(response + "\n")
            
        except KeyboardInterrupt:
            print("\nExiting...")
            break
        except Exception as e:
            print(f"Error: {e}")

    if mongo_client:
        mongo_client.close()

# === Entry Point ===
if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "web":
        logging.info("Starting web server on port 5000...")
        app.run(host="0.0.0.0", port=5000)
    else:
        terminal_chat()
        