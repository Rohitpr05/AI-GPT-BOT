import React, { useState, useEffect } from 'react';
import Sidebar from './components/sidebar';
import ChatMessage from './components/ChatMessage';
import Footer from './components/Footer';
import LoadingIndicator from './components/LoadingIndicator';
import NewChatButton from './components/NewChatButton';
import Login from "./components/loginpage/Login";
import './App.css';

function App() {
  const [user, setUser] = useState(null);
  const [messages, setMessages] = useState([]);
  const [loading, setLoading] = useState(false);
  const [chatStarted, setChatStarted] = useState(false);
  const [recentChats, setRecentChats] = useState([]);
  const [authenticated, setAuthenticated] = useState(false);

  // Check if user is already logged in (from local storage)
  useEffect(() => {
    const token = localStorage.getItem('token');
    const savedUser = localStorage.getItem('user');
    
    if (token && savedUser) {
      try {
        const userObj = JSON.parse(savedUser);
        setUser({
          name: userObj.name,
          avatar: null,
          orgName: userObj.organization || userObj.name,
          orgInitial: (userObj.organization || userObj.name).charAt(0),
          orgUrl: userObj.website || ''
        });
        setAuthenticated(true);
        fetchUserChats(token);
      } catch (error) {
        console.error('Error parsing user data:', error);
        logout();
      }
    }
  }, []);

  // Fetch user's recent chats from the server
  const fetchUserChats = async (token) => {
    try {
      const response = await fetch('/api/chats', {
        headers: {
          'Authorization': `Bearer ${token}`
        }
      });
      
      if (response.ok) {
        const chats = await response.json();
        setRecentChats(chats.map(chat => ({
          id: chat._id,
          title: chat.title,
          selected: false
        })));
      }
    } catch (error) {
      console.error('Error fetching chats:', error);
    }
  };

  // Initialize with advisor message
  useEffect(() => {
    if (authenticated) {
      setMessages([
        {
          id: 'advisor',
          type: 'advisor',
          title: 'Message Advisor',
          content: 'Here you can talk to our virtual product advisor for shower trays. Simply tell us how we can help you and he will advise you like a human expert in a specialty store.'
        }
      ]);
    }
  }, [authenticated]);

  const handleLogin = (userData) => {
    setUser({
      name: userData.name,
      avatar: null,
      orgName: userData.organization || userData.name,
      orgInitial: (userData.organization || userData.name).charAt(0),
      orgUrl: userData.website || ''
    });
    setAuthenticated(true);
    
    // Fetch user's chats
    const token = localStorage.getItem('token');
    if (token) {
      fetchUserChats(token);
    }
  };

  const logout = () => {
    localStorage.removeItem('token');
    localStorage.removeItem('user');
    setUser(null);
    setAuthenticated(false);
    setMessages([]);
    setRecentChats([]);
  };

  const handleNewChat = () => {
    setMessages([
      {
        id: 'advisor',
        type: 'advisor',
        title: 'Message Advisor',
        content: 'Here you can talk to our virtual product advisor for shower trays. Simply tell us how we can help you and he will advise you like a human expert in a specialty store.'
      }
    ]);
    setChatStarted(false);
  };

  // Function to call the Python API
  const fetchBotResponse = async (userMessage) => {
    try {
      const response = await fetch('http://localhost:5000/chat', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          message: userMessage
        })
      });

      if (!response.ok) {
        throw new Error('Failed to get response from advisor');
      }

      const data = await response.json();
      return data.response;
    } catch (error) {
      console.error('Error fetching bot response:', error);
      return "I'm having trouble connecting to the advisor. Please try again later.";
    }
  };

  const handleSendMessage = async (content) => {
    // Add user message
    const userMessage = {
      id: Date.now().toString(),
      sender: user.name,
      content,
      timestamp: new Date()
    };
    
    setMessages(prev => [...prev, userMessage]);
    setLoading(true);
    setChatStarted(true);
    
    try {
      // Get response from Python API
      const botResponse = await fetchBotResponse(content);
      
      const botMessage = {
        id: (Date.now() + 1).toString(),
        sender: 'Bot',
        content: botResponse,
        timestamp: new Date()
      };
      
      setMessages(prev => [...prev, botMessage]);
      
      // Update recent chats with this new conversation
      if (recentChats.length === 0 || recentChats[0].title !== content) {
        const newChat = {
          id: Date.now().toString(),
          title: content.length > 25 ? content.substring(0, 25) + '...' : content,
          selected: true
        };
        
        setRecentChats(prev => [
          newChat,
          ...prev.map(chat => ({ ...chat, selected: false })).slice(0, 4)
        ]);
      }
    } catch (error) {
      console.error('Error in chat:', error);
      setMessages(prev => [...prev, {
        id: (Date.now() + 1).toString(),
        sender: 'Bot',
        content: "Sorry, I encountered an error. Please try again.",
        timestamp: new Date()
      }]);
    } finally {
      setLoading(false);
    }
  };

  if (!authenticated) {
    return <Login onLogin={handleLogin} />;
  }

  return (
    <div className="app-container">
      <Sidebar 
        user={user} 
        recentChats={recentChats}
        onNewChat={handleNewChat}
        onLogout={logout}
      />
      
      <div className="chat-container">
        <div className="chat-header">
          Hi, Welcome !
        </div>
        
        <div className="chat-content">
          {messages.map((message) => (
            <ChatMessage
              key={message.id}
              message={message}
              isUser={message.sender === user.name}
            />
          ))}
          
          {loading && <LoadingIndicator />}
          
          {!chatStarted && !loading && (
            <div className="empty-state">
              <NewChatButton onClick={() => handleSendMessage('Hello, I need help choosing a shower tray.')} />
            </div>
          )}
        </div>
        
        <Footer onSendMessage={handleSendMessage} />
      </div>
    </div>
  );
}

export default App;