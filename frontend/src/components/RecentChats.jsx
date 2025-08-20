import React, { useEffect, useState } from 'react';
import axios from 'axios';

const RecentChats = ({ userId, onChatSelect }) => {
    const [chats, setChats] = useState([]);

    useEffect(() => {
        if (!userId) return;

        // Fetch the recent chats for the logged-in user from the backend
        const fetchChats = async () => {
            try {
                const response = await axios.get(`/chats/${userId}`);
                setChats(response.data.chats);
            } catch (error) {
                console.error('Error fetching chats:', error);
            }
        };

        fetchChats();
    }, [userId]);

    return (
        <div>
            <h3>Recent Chats</h3>
            <ul>
                {chats.map((chat) => (
                    <li key={chat._id} onClick={() => onChatSelect(chat)}>
                        {chat.name} - {chat.date}
                    </li>
                ))}
            </ul>
        </div>
    );
};

export default RecentChats;
