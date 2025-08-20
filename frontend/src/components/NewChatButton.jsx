import React from 'react';

const NewChatButton = ({ onClick }) => {
  return (
    <button className="new-chat-button-main" onClick={onClick}>
      Start new chat
    </button>
  );
};

export default NewChatButton;