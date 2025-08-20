import React from 'react';
import logo from './logo.png'; // Make sure logo.png is in the same directory

const ChatMessage = ({ message, isUser }) => {
  return (
    <div className={`message ${isUser ? 'user-message' : 'bot-message'}`}>
      <div className="message-avatar">
        {isUser ? (
          <div className="user-initial">{message.sender.charAt(0)}</div>
        ) : (
          <img src={logo} alt="Bot Logo" className="bot-logo" />
        )}
      </div>
      <div className="message-content">
        {message.content}
      </div>
    </div>
  );
};

export default ChatMessage;